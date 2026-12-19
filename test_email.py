import os
import smtplib
from email.message import EmailMessage
from dotenv import load_dotenv

load_dotenv()

sender_email = os.getenv("EMAIL_ADDRESS")
app_password = os.getenv("EMAIL_APP_PASSWORD")

receiver_email = input("Enter the email where you want to receive the test email: ")

message = EmailMessage()
message["Subject"] = "SafePath Email Test"
message["From"] = sender_email
message["To"] = receiver_email

message.set_content(
    "Hello!\n\n"
    "This is a test email from the SafePath project.\n\n"
    "Gmail SMTP is working successfully."
)

try:
    with smtplib.SMTP("smtp.gmail.com", 587) as server:
        server.starttls()
        server.login(sender_email, app_password)
        server.send_message(message)

    print("\nSUCCESS: Test email sent successfully!")

except Exception as e:
    print("\nERROR: Email could not be sent.")
    print("Details:", e)