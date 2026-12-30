import requests
import pandas as pd
from datetime import datetime
import time
import pytz
import random
import base64
import re

#initial configs
LOCAL_SERVER = "http://127.0.0.1:3333"
API_TOKEN = "your_api_token"
SESSION = "your_session"
SESSION_KEY = "your_session_key"
#setting up a daily load so Meta doesnt block the number
MAX_DAILY_LOAD = 100
#phone number to send reports
ADMIN = "your_number"

#dictionary containing the dates the client has to be notified about
placas = {"0": "21/01/2026", "1" : "22/01/2026","2" : "23/01/2026", "3" : "26/01/2026", "4" : "27/01/2026", "5" : "28/01/2026", "6" : "29/01/2026", "7" : "30/01/2026", "8": "02/02/2026", "9" : "03/02/2026"}


def send_message(number, message):
    url = f"{LOCAL_SERVER}/sendText"

    #headers the myzap api sentText function requires
    headers = {
        "Content-Type": "application/json",
        "apitoken": API_TOKEN,
        "sessionkey": SESSION_KEY
    }

    #sets up the payload to be put in the json
    payload = {
        "session": SESSION,
        "number": number,
        "text": message
    }

    
    try:
        response = requests.post(url, json=payload, headers=headers, timeout=30)
        data = response.json()

        print("Resposta da API:")
        print(f"Status HTTP: {response.status_code}")
        
        #checks if the message was sent
        if data.get("result") == 200:
            #if sent it loads the timestamp from the json to the variable so it can be saved later on and returns True
            timestamp = data.get("data",{}).get("timestamp","")
            return True, timestamp
        elif data.get("response") == False:
            profile = data.get("profile",{})
            #the json is different if the message is not sent, so it checks that value and returns False
            if not profile.get("numberExists", True):
                return False, None
            
        return False, None

    except Exception as e:
        #checks for other kinds of errors
        print(f"Erro : {e}")
        return False, None

def start_session():
    #same as the curl POST /start from the README, it opens the session in the myzap server so it can generate the qr code
    headers = {
        "Content-Type": "application/json",
        "apitoken": API_TOKEN,
        "sessionkey": SESSION_KEY
    }
    try:
        requests.post(f"{LOCAL_SERVER}/start", json={"session": SESSION}, headers=headers, timeout=60)
    except requests.exceptions.ReadTimeout:
        #the server can take a while to answer while it opens the browser, the qr code may still be generated, so it keeps going
        pass


def get_qr_code():
    #same as the curl GET /getQrCode from the README, returns the png bytes of the qr code or None if it isnt ready yet
    headers = {"apitoken": API_TOKEN}
    params = {"session": SESSION, "sessionkey": SESSION_KEY}
    response = requests.get(f"{LOCAL_SERVER}/getQrCode", params=params, headers=headers, timeout=30)

    #png files always start with these bytes, so if they are there the qr code is ready
    if response.content.startswith(b"\x89PNG"):
        return response.content

    #some versions of the api send the qr code inside a json as base64 text
    try:
        data = response.json()
    except ValueError:
        return None
    qr = data.get("qrcode") or data.get("qrCode") or data.get("base64Qr") or ""
    if isinstance(qr, str) and "base64," in qr:
        return base64.b64decode(qr.split("base64,", 1)[1])
    return None


def delete_session():
    #after a disconnect the myzap session cant be used again, so it is deleted (logs out whatsapp and erases it from the myzap database)
    #the handler only reads the session from the body, the sessionkey is sent just in case
    headers = {
        "Content-Type": "application/json",
        "apitoken": API_TOKEN,
        "sessionkey": SESSION_KEY
    }
    try:
        response = requests.post(f"{LOCAL_SERVER}/deleteSession", json={"session": SESSION}, headers=headers, timeout=60)
        print(f"Excluindo a sessao {SESSION}: HTTP {response.status_code}")
        return response.ok
    except Exception as e:
        print(f"Erro ao excluir a sessao: {e}")
        return False


def clean_phone(value):
    #the spreadsheet comes with numbers like (21)91234-5678, 2191234-5678 or 2(21)9123-45678, so only the digits are kept
    #a number read as float ends with .0, which is taken out first so the 0 doesnt become a digit
    text = str(value).strip()
    if text.endswith('.0'):
        text = text[:-2]
    return re.sub(r'\D', '', text)


#the file can be passed by the graphic interface, if not it uses the default path
def result_datasheet(file = "D:\\Escritorio\\IPVA_2026_filtered.csv"):

    #reads the file to check phone numbers
    #every column is read as text: numbers dont become floats (21912345678.0) and empty columns dont break the fillna below
    df = pd.read_csv(file,encoding = "ISO-8859-1", sep = ';', dtype = str)

    #renames the 'Modêlo' column to 'Modelo', the accent can be read wrong depending on how the csv was saved, so it matches the start of the name
    df = df.rename(columns={col: 'Modelo' for col in df.columns if col.strip().lower().startswith('mod')})
    
    #fills the empty cells with empty string to avoid errors in the loop ahead
    df = df.fillna('')

    #transforms the float numbers in the columns as strings and delete the .0 at the end (only at the end, a .0 in the middle is kept)
    #the rest of the formatting is kept in the spreadsheet, the numbers are cleaned only when sending (clean_phone)
    if 'Fax ou Cel' in df.columns:
        df['Fax ou Cel'] = df['Fax ou Cel'].astype(str).str.replace(r'\.0$', '', regex=True)
    
    if 'TelRes' in df.columns:
        df['TelRes'] = df['TelRes'].astype(str).str.replace(r'\.0$', '', regex=True)
    
    #creates the Status and Timestamp columns for internal control later 
    if 'Status' not in df.columns:
        df['Status'] = ''
    if 'Horario' not in df.columns:
        df['Horario'] = ''

    #sorts by the final digit of the plate, so the messages go in the order of the due dates and the saved spreadsheet stays sorted
    #stable keeps the original order of the rows with the same final digit
    df['Final'] = df['Placa'].astype(str).str.strip().str.replace('-', '', regex=False).str[-1:]
    df = df.sort_values('Final', kind='stable').drop(columns='Final').reset_index(drop=True)

    #creates variables for progress check
    sent_today = 0
    invalid = 0
    
    #lists of greetings and connectors to make the message seem more humane and not bot-like
    greetings = ['Ola', 'Oi', 'E ai']
    connectors = ["aqui e o", "e o","sou o"]
    
    #creating variables for error checking and taking out the year that is hardcoded
    #keeps the rows that failed in a row, so they can be cleared if the API disconnects
    failed_streak = []
    #tells the interface if the run stopped because whatsapp disconnected
    disconnected = False
    current_year = datetime.now().year
    tax_free = current_year - 15

    for index, row in df.iterrows():
        #checks if the model year of the car is 15 years old or greater, if it is the car doesnt pay taxes
        if int(row['Modelo']) < tax_free:
            df.at[index, 'Status'] = 'Isento'
            continue
        
        #the program is run a number of times so Meta doesnt block the number, so if the column Status is empty, thats where it has to begin from
        if row['Status'] != '':
            continue

        #the due date comes from the final digit of the plate, an empty or wrong plate would stop the whole program
        final = str(row['Placa']).strip().replace('-', '')[-1:]
        if final not in placas:
            df.at[index, 'Status'] = 'Placa Invalida'
            continue

        #breaks the loop if it reaches the daily load
        if sent_today >= MAX_DAILY_LOAD:
            break
        
        #makes the greeting and connector random
        greeting = random.choice(greetings)
        connector = random.choice(connectors)

        number = clean_phone(row['Fax ou Cel'])
        tel_res = clean_phone(row.get('TelRes',''))
        name = row['Nome'].split()[0]
        #sets up the message to be sent
        message = f"{greeting}, {name} {connector} Jorginho Miranda, tudo bem? Seu veiculo {row['Marca']} com placa {row['Placa']} e RENAVAM {row['Renavam']} tem o IPVA vencendo dia {placas[final]}."

        sent = False
        timestamp = None

        if number and number.isdigit():
            if len(number) == 11:
                #if the number includes the DDD, the length will be 11, so it adds the DDI and sends the message
                print(f"Tentando: 55{number}")
                sent, timestamp = send_message(f"55{number}", message)
            
            elif len(number) == 9:
                #if it doesnt include the DDD, it tries filling with the most common DDD's the client works with
                for ddd in ["5524","5521","5532"]:
                    print(f"Tentando: {ddd}{number}")
                    sent, timestamp = send_message(f"{ddd}{number}", message)
                    if sent:
                        break
        
        #in case the number in the 'Fax ou Cel' column doesnt work, we go to the 'TelRes' column to try it, doing the same checks as before
        if not sent and tel_res and tel_res.isdigit():
            if len(tel_res) == 11:
                print(f"Tentando: 55{tel_res}")
                sent, timestamp = send_message(f"55{tel_res}", message)
            
            elif len(tel_res) == 9:
                for ddd in ["5524","5521","5532"]:
                    print(f"Tentando: {ddd}{tel_res}")
                    sent, timestamp = send_message(f"{ddd}{tel_res}", message)
                    if sent:
                        break
        if sent:
            #if the message is sent we put the Sent label in the Status column and the time it was sent in the Timestamp (Horario) column
            dt_brasilia = datetime.fromtimestamp(timestamp, tz=pytz.timezone('America/Sao_Paulo'))
            formatted_datetime = dt_brasilia.strftime("%d/%m/%Y %H:%M:%S")
            
            df.at[index,'Status'] = 'Enviado'
            df.at[index,'Horario'] = formatted_datetime
            sent_today+=1
            failed_streak = []

        else:
            #if the message is not sent we put the invalid number label in the status column so the client knows that this number wasnt notified
            df.at[index,'Status'] = 'Numero Invalido'
            invalid+=1
            failed_streak.append(index)
        #puts a timer at every 65 numbers so that Meta wont see as a spamming bot
        if sent_today > 0 and sent_today % 65 == 0:
            time.sleep(300)

        #a timer between every message so Meta wont see it as a spamming bot
        time.sleep(random.randint(30,40))
        
        #if the API disconnects it will see every number as invalid, so we add this check so the program ends
        if len(failed_streak) >= 10:
            print("API desconectada")
            #erases exactly the rows that failed in a row (skipping exempt rows in between), so they are tried again the next time it runs
            for i in failed_streak:
                df.at[i, 'Status'] = ''
            #those rows were not really invalid, so they don't count in the report
            invalid -= len(failed_streak)
            disconnected = True

            break
    
    #at the end of the loop sends a report to the administrator so it knows how the program ran
    #the totals are counted from the spreadsheet itself, so they include the previous runs
    total_sent = (df['Status'] == 'Enviado').sum()
    total_invalid = (df['Status'] == 'Numero Invalido').sum()
    total_exempt = (df['Status'] == 'Isento').sum()
    remaining = (df['Status'] == '').sum()
    admin_message = (f"REPORT:\nEnviados hoje: {sent_today};\nInvalidos hoje: {invalid};\n"
                     f"Total enviados: {total_sent};\nTotal invalidos: {total_invalid};\n"
                     f"Isentos: {total_exempt};\nRestantes: {remaining}")
    send_message(ADMIN, admin_message)
        

    #saves the changes made in the datasheet back into the file        
    df.to_csv(file, index = False, sep=';', encoding='ISO-8859-1')

    return "disconnected" if disconnected else "ok"


if __name__ == "__main__":
    result_datasheet()