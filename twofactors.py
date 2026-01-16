import os
import pyotp, qrcode, cv2
from cryptography.fernet import Fernet

TOTP_FILE = "key.txt"
ENV_KEY_NAME = "FERNET_KEY_BANK"

def get_fernet():
    key_str = os.environ[ENV_KEY_NAME]      # string desde variable de entorno
    key = key_str.encode()                  # convertir a bytes
    return Fernet(key)

def create_totp():
    f = get_fernet()

    if os.path.exists(TOTP_FILE):
        # leer secreto TOTP cifrado y descifrarlo
        with open(TOTP_FILE, "r") as file:
            encrypted_secret = file.read()
        secret_key = f.decrypt(encrypted_secret.encode()).decode()
    else:
        # generar nuevo secreto TOTP y guardarlo cifrado
        secret_key = pyotp.random_base32()
        encrypted_secret = f.encrypt(secret_key.encode()).decode()
        with open(TOTP_FILE, "w") as file:
            file.write(encrypted_secret)

    # usar el secreto en claro solo en RAM
    uri = pyotp.TOTP(secret_key).provisioning_uri(
        name="filenomber",
        issuer_name="farelian app"
    )
    print(uri)
    qrcode.make(uri).save("totp.png")
    img = cv2.imread("totp.png")
    cv2.imshow("QR Code - Scan with Authenticator App", img)
    print("press any key to close the window...")
    cv2.waitKey()
    cv2.destroyAllWindows()
    os.remove("totp.png")

def verify_totp(code: str) -> bool:
    f = get_fernet()
    with open(TOTP_FILE, "r") as file:
        encrypted_secret = file.read()
    secret_key = f.decrypt(encrypted_secret.encode()).decode()

    totp = pyotp.TOTP(secret_key)
    return totp.verify(code)

