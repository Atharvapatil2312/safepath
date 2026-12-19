# SafePath

## Run locally

Install the Python dependencies and make sure MongoDB is running locally:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Email verification requires SMTP settings in the environment (or a local gitignored `.env` file) before Flask starts.
For Gmail, use `smtp.gmail.com` and a 16-character Google **App Password** (requires 2-Step Verification enabled on your Google Account; your regular Gmail password will be rejected by Google SMTP).

For example, in PowerShell:

```powershell
$env:SAFEPATH_SECRET_KEY="replace-with-a-random-secret-key"
$env:SAFEPATH_SMTP_HOST="smtp.gmail.com"
$env:SAFEPATH_SMTP_PORT="587"
$env:SAFEPATH_SMTP_USERNAME="your-email@gmail.com"
$env:SAFEPATH_SMTP_PASSWORD="sfpkuktmsmlnbhrf"
$env:SAFEPATH_SMTP_FROM="safepath1234@gmail.com"
.\.venv\Scripts\python.exe -m flask --app app run
```

Alternatively, copy those `KEY=VALUE` pairs (without `$env:`) into a local `.env` file in the project root so you don't have to re-enter them each time.

Port `587` uses STARTTLS; port `465` uses SMTP over SSL. If the sender address
matches the SMTP username, `SAFEPATH_SMTP_FROM` can be omitted. Keep the secret
key and SMTP credentials out of source control (`.env` is gitignored). Set the
same secret key each time the app starts so existing sessions remain valid.

Verification codes expire after 10 minutes, allow five attempts, and can be
resent once per minute.
