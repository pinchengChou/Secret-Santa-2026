"""Send a harmless test message to one explicitly entered address, without touching the event database."""
import getpass, smtplib, ssl, re
from email.message import EmailMessage
sender=input('Gmail bot address: ').strip()
recipient=input('Your test recipient address: ').strip()
for address in (sender,recipient):
    if not re.fullmatch(r'[^\s@<>;,]+@[^\s@<>;,]+\.[^\s@<>;,]+',address): raise SystemExit('Invalid address')
password=getpass.getpass('Gmail app password (hidden): ').replace(' ','')
with smtplib.SMTP_SSL('smtp.gmail.com',465,context=ssl.create_default_context(),timeout=20) as smtp:
    smtp.login(sender,password)
    for subject,body in [('匿名任務測試','禮物注音：ㄅ ㄗ\n線索：冬天會用到。\n此為測試信，無真實參加者資料。'),('寄件資訊測試','收件姓名：測試人員\n收件門市：測試門市\n收件電話：0900000000\n此為測試信，請勿實際寄件。')]:
        msg=EmailMessage();msg['From']=f'Christmas Gift Bot <{sender}>';msg['To']=recipient;msg['Subject']='[TEST] '+subject;msg.set_content(body);smtp.send_message(msg)
print('SMTP accepted both test messages. Check inbox and spam folder.')
