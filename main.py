from flask import Flask, render_template, request, redirect, url_for, session, flash
import sqlite3
import os
import random
import re
from passlib.hash import argon2
from cryptography.fernet import Fernet
import pyotp
import qrcode
from io import BytesIO
import base64

app = Flask(__name__)
app.secret_key = "bank_secure_2026_clave_super_secreta_muy_larga"
DB_FILE = "bank.db"
FERNET_KEY = os.environ.get("FERNET_KEY_BANK", Fernet.generate_key().decode())

CURP_REGEX = r"^[A-Z]{4}[0-9]{6}[HM][A-Z]{5}[0-9A-Z][0-9]$"

def get_fernet():
    return Fernet(FERNET_KEY.encode())

def init_db():
    conn = sqlite3.connect(DB_FILE)
    cur = conn.cursor()
    
    # Tabla users COMPLETA con CURP y banned
    cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username VARCHAR(50) UNIQUE NOT NULL,
            email VARCHAR(100),
            curp VARCHAR(18) UNIQUE,
            password_hash VARCHAR(255) NOT NULL,
            role VARCHAR(20) DEFAULT 'user',
            totp_enabled BOOLEAN DEFAULT 0,
            totp_secret TEXT,
            banned BOOLEAN DEFAULT 0,
            banned_at TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    
    # Agregar columnas faltantes
    cur.execute("PRAGMA table_info(users)")
    columns = [col[1] for col in cur.fetchall()]
    if 'curp' not in columns:
        cur.execute("ALTER TABLE users ADD COLUMN curp VARCHAR(18) UNIQUE")
    if 'banned' not in columns:
        cur.execute("ALTER TABLE users ADD COLUMN banned BOOLEAN DEFAULT 0")
    if 'banned_at' not in columns:
        cur.execute("ALTER TABLE users ADD COLUMN banned_at TIMESTAMP")
    if 'role' not in columns:
        cur.execute("ALTER TABLE users ADD COLUMN role VARCHAR(20) DEFAULT 'user'")
    
    cur.execute("""
        CREATE TABLE IF NOT EXISTS accounts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            balance REAL DEFAULT 10000.00,
            account_number VARCHAR(20) UNIQUE,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            from_account INTEGER,
            to_account INTEGER,
            amount REAL,
            type VARCHAR(20),
            status VARCHAR(20) DEFAULT 'completed',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    
    conn.commit()
    conn.close()

def init_bank():
    conn = sqlite3.connect(DB_FILE)
    cur = conn.cursor()
    cur.execute("SELECT id FROM users WHERE username = 'admin'")
    if not cur.fetchone():
        admin_hash = argon2.hash(open("key.txt", "r").read().encode())
        cur.execute("INSERT INTO users (username, password_hash, role, curp) VALUES ('admin', ?, 'admin', 'ADMINGO001231HDFMLR00')", (admin_hash,))
        admin_id = cur.lastrowid
        account_num = "MX99ADMIN78129345"
        
        # ✅ CAMBIO: Admin también $0
        cur.execute("INSERT INTO accounts (user_id, account_number, balance) VALUES (?, ?, 0.00)", (admin_id, account_num))
        print("✅ Admin creado: admin/admin123 (Saldo inicial: $0)")
    conn.commit()
    conn.close()


def validate_curp(curp):
    return bool(re.match(CURP_REGEX, curp.upper()))

def register(username, email, curp, password):
    if not validate_curp(curp):
        return False, "CURP inválido"
    if len(password) < 6:
        return False, "Contraseña muy corta"
    
    conn = sqlite3.connect(DB_FILE)
    cur = conn.cursor()
    pwd_hash = argon2.hash(password)
    
    try:
        cur.execute("INSERT INTO users (username, email, curp, password_hash) VALUES (?, ?, ?, ?)", 
                   (username, email, curp.upper(), pwd_hash))
        user_id = cur.lastrowid
        
        # ✅ CAMBIO: $0 saldo inicial
        account_number = f"MX99BANK{user_id:06d}{random.randint(1000,9999)}"
        cur.execute("INSERT INTO accounts (user_id, account_number, balance) VALUES (?, ?, 0.00)", 
                   (user_id, account_number))
        conn.commit()
        conn.close()
        return True, "Registro exitoso - Saldo inicial: $0"
    except sqlite3.IntegrityError:
        conn.close()
        return False, "Usuario o CURP ya existe"

def login(username, password):
    conn = sqlite3.connect(DB_FILE)
    cur = conn.cursor()
    cur.execute("SELECT id, password_hash, totp_enabled, role, banned FROM users WHERE username = ?", (username,))
    row = cur.fetchone()
    conn.close()
    
    if not row:
        return False
    
    if row[4]:  # banned
        return False
    
    if argon2.verify(password, row[1]):
        session['user_id'] = row[0]
        session['username'] = username
        session['totp_enabled'] = row[2]
        session['role'] = row[3] or 'user'
        return True
    return False

def get_user_account(user_id):
    conn = sqlite3.connect(DB_FILE)
    cur = conn.cursor()
    cur.execute("SELECT id, user_id, balance, account_number, created_at FROM accounts WHERE user_id = ?", (user_id,))
    account = cur.fetchone()
    conn.close()
    
    # 🔧 Convertir SOLO el balance (índice 2) a float
    if account:
        account_list = list(account)
        try:
            account_list[2] = float(account_list[2])  # balance está en posición 2
        except (ValueError, TypeError):
            account_list[2] = 0.0
        account = tuple(account_list)
    
    return account


def make_transfer(from_user_id, to_account_number, amount):
    amount = float(amount)
    if amount <= 0: return False, "Monto inválido"
    
    conn = sqlite3.connect(DB_FILE)
    cur = conn.cursor()
    
    # Usuario origen
    cur.execute("SELECT u.id, u.role, a.id, a.balance FROM users u JOIN accounts a ON u.id = a.user_id WHERE u.id = ?", (from_user_id,))
    from_user = cur.fetchone()
    if not from_user: 
        conn.close()
        return False, "Cuenta origen no encontrada"
    
    from_account_id = from_user[2]
    from_role = from_user[1]
    
    # Cuenta destino
    cur.execute("SELECT id FROM accounts WHERE account_number = ?", (to_account_number,))
    to_account = cur.fetchone()
    if not to_account:
        conn.close()
        return False, "Cuenta destino no encontrada"
    
    # ✅ ADMIN INFINITO
    if from_role == 'admin':
        cur.execute("UPDATE accounts SET balance = balance + ? WHERE id = ?", (amount, to_account[0]))
    else:
        from_balance = float(from_user[3])
        if from_balance < amount:
            conn.close()
            return False, "Saldo insuficiente"
        cur.execute("UPDATE accounts SET balance = balance - ? WHERE id = ?", (amount, from_account_id))
        cur.execute("UPDATE accounts SET balance = balance + ? WHERE id = ?", (amount, to_account[0]))
    
    cur.execute("INSERT INTO transactions (from_account, to_account, amount, type) VALUES (?, ?, ?, 'transfer')", 
                (from_account_id, to_account[0], amount))
    
    conn.commit()
    conn.close()
    return True, "Transferencia exitosa"


def ban_user(user_id):
    conn = sqlite3.connect(DB_FILE)
    cur = conn.cursor()
    cur.execute("UPDATE users SET banned = 1, banned_at = CURRENT_TIMESTAMP WHERE id = ? AND role != 'admin'", (user_id,))
    result = cur.rowcount
    conn.commit()
    conn.close()
    return result > 0

def unban_user(user_id):
    conn = sqlite3.connect(DB_FILE)
    cur = conn.cursor()
    cur.execute("UPDATE users SET banned = 0, banned_at = NULL WHERE id = ?", (user_id,))
    result = cur.rowcount
    conn.commit()
    conn.close()
    return result > 0

def verify_totp(code, username):
    try:
        conn = sqlite3.connect(DB_FILE)
        cur = conn.cursor()
        cur.execute("SELECT totp_secret FROM users WHERE username = ?", (username,))
        row = cur.fetchone()
        conn.close()
        
        if not row or not row[0]:
            return False
        
        f = get_fernet()
        secret_key = f.decrypt(row[0].encode()).decode()
        totp = pyotp.TOTP(secret_key)
        return totp.verify(code)
    except:
        return False

# RUTAS
@app.route('/')
def index():
    if 'user_id' in session:
        return redirect(url_for('dashboard'))
    return render_template('login.html')

@app.route('/login', methods=['POST'])
def do_login():
    username = request.form['username']
    password = request.form['password']
    
    if login(username, password):
        if session.get('totp_enabled'):
            return redirect(url_for('totp_verify'))
        return redirect(url_for('dashboard'))
    flash('Usuario o contraseña incorrectos, o cuenta baneada.', 'error')
    return redirect(url_for('index'))

@app.route('/register', methods=['POST'])
def do_register():
    username = request.form['username']
    email = request.form['email']
    curp = request.form['curp']
    password = request.form['password']
    
    success, message = register(username, email, curp, password)
    flash(message, 'success' if success else 'error')
    return redirect(url_for('index'))

@app.route('/totp-verify')
def totp_verify():
    if 'user_id' not in session:
        return redirect(url_for('index'))
    return render_template('totp.html')

@app.route('/totp-submit', methods=['POST'])
def totp_submit():
    code = request.form['totp_code']
    if verify_totp(code, session['username']):
        flash('¡2FA verificado!', 'success')
        return redirect(url_for('dashboard'))
    flash('Código TOTP inválido', 'error')
    return redirect(url_for('totp_verify'))

@app.route('/dashboard')
def dashboard():
    if 'user_id' not in session:
        return redirect(url_for('index'))
    account = get_user_account(session['user_id'])
    return render_template('dashboard.html', account=account)

@app.route('/transfer', methods=['GET', 'POST'])
def transfer():
    if 'user_id' not in session:
        return redirect(url_for('index'))
    
    account = get_user_account(session['user_id'])
    if request.method == 'POST':
        to_account = request.form['account_number']
        amount = request.form['amount']
        success, message = make_transfer(session['user_id'], to_account, amount)
        flash(message, 'success' if success else 'error')
        return redirect(url_for('transfer'))
    
    return render_template('transfer.html', account=account)

@app.route('/accounts')
def accounts():
    if 'user_id' not in session:
        return redirect(url_for('index'))
    
    account = get_user_account(session['user_id'])
    
    conn = sqlite3.connect(DB_FILE)
    cur = conn.cursor()
    
    # ✅ QUERY SIMPLE Y SEGURA - EXACTAMENTE 8 campos
    cur.execute("""
        SELECT 
            t.id,
            t.created_at,
            a.account_number as from_account,
            t.amount,
            t.type,
            b.account_number as to_account,
            t.status,
            t.created_at as full_date
        FROM transactions t 
        JOIN accounts a ON t.from_account = a.id 
        JOIN accounts b ON t.to_account = b.id 
        WHERE a.user_id = ? OR b.user_id = ? 
        ORDER BY t.created_at DESC 
        LIMIT 10
    """, (session['user_id'], session['user_id']))
    
    transactions = cur.fetchall()
    conn.close()
    
    return render_template('accounts.html', account=account, transactions=transactions)


@app.route('/setup-totp')
def setup_totp():
    if 'user_id' not in session:
        return redirect(url_for('index'))
    
    try:
        f = get_fernet()
        secret_key = pyotp.random_base32()
        encrypted_secret = f.encrypt(secret_key.encode()).decode()
        
        conn = sqlite3.connect(DB_FILE)
        cur = conn.cursor()
        cur.execute("UPDATE users SET totp_secret = ?, totp_enabled = 1 WHERE id = ?", 
                   (encrypted_secret, session['user_id']))
        conn.commit()
        conn.close()
        
        uri = pyotp.TOTP(secret_key).provisioning_uri(
            name=session['username'], issuer_name="Bank Secure"
        )
        qr = qrcode.make(uri)
        img_buffer = BytesIO()
        qr.save(img_buffer, format='PNG')
        img_str = base64.b64encode(img_buffer.getvalue()).decode()
        
        return render_template('totp_setup.html', qr_code=img_str, secret=secret_key)
    except Exception as e:
        flash(f'Error configurando 2FA: {str(e)}', 'error')
        return redirect(url_for('dashboard'))

@app.route('/admin')
def admin_panel():
    if 'user_id' not in session or session.get('role') != 'admin':
        flash('Acceso denegado', 'error')
        return redirect(url_for('dashboard'))
    
    conn = sqlite3.connect(DB_FILE)
    cur = conn.cursor()
    cur.execute("SELECT id, username, email, curp, role, banned, banned_at FROM users ORDER BY id")
    users = cur.fetchall()
    cur.execute("SELECT a.*, u.username FROM accounts a JOIN users u ON a.user_id = u.id ORDER BY a.id")
    accounts = cur.fetchall()
    conn.close()
    
    return render_template('admin.html', users=users, accounts=accounts)

@app.route('/admin/create-user', methods=['POST'])
def admin_create_user():
    if session.get('role') != 'admin':
        return redirect(url_for('dashboard'))
    
    username = request.form['username']
    email = request.form['email']
    curp = request.form['curp'].upper()
    password = request.form['password']
    
    conn = sqlite3.connect(DB_FILE)
    cur = conn.cursor()
    pwd_hash = argon2.hash(password)
    try:
        cur.execute("INSERT INTO users (username, email, curp, password_hash, role) VALUES (?, ?, ?, ?, 'user')", 
                   (username, email, curp, pwd_hash))
        user_id = cur.lastrowid
        account_number = f"MX99BANK{user_id:06d}{random.randint(1000,9999)}"
        
        # ✅ CAMBIO: $0 saldo
        cur.execute("INSERT INTO accounts (user_id, account_number, balance) VALUES (?, ?, 0.00)", 
                   (user_id, account_number))
        conn.commit()
        flash('Usuario creado con saldo inicial $0', 'success')
    except sqlite3.IntegrityError:
        flash('Usuario o CURP ya existe', 'error')
    finally:
        conn.close()
    
    return redirect(url_for('admin_panel'))


@app.route('/admin/ban/<int:user_id>', methods=['POST'])
def admin_ban_user(user_id):
    if session.get('role') != 'admin':
        return redirect(url_for('dashboard'))
    if ban_user(user_id):
        flash('Usuario baneado exitosamente', 'success')
    else:
        flash('Error al banear usuario (puede ser admin)', 'error')
    return redirect(url_for('admin_panel'))

@app.route('/admin/unban/<int:user_id>', methods=['POST'])
def admin_unban_user(user_id):
    if session.get('role') != 'admin':
        return redirect(url_for('dashboard'))
    if unban_user(user_id):
        flash('Usuario desbaneado exitosamente', 'success')
    else:
        flash('Error al desbanear usuario', 'error')
    return redirect(url_for('admin_panel'))

@app.route('/delete-account', methods=['POST'])
def delete_account():
    if 'user_id' not in session:
        return redirect(url_for('index'))
    
    if request.form.get('confirm') == 'yes' and session.get('role') != 'admin':
        conn = sqlite3.connect(DB_FILE)
        cur = conn.cursor()
        cur.execute("DELETE FROM users WHERE id = ?", (session['user_id'],))
        conn.commit()
        conn.close()
        flash('Cuenta eliminada permanentemente.', 'info')
        session.clear()
    
    return redirect(url_for('index'))

@app.route('/logout')
def logout():
    session.clear()
    flash('Sesión cerrada exitosamente.', 'info')
    return redirect(url_for('index'))

if __name__ == '__main__':
    init_db()
    init_bank()
    print("🚀 Banco Secure iniciado en http://localhost:5000")
    print("👑 Admin: admin / admin123")
    app.run(debug=True, host='0.0.0.0', port=5000)

