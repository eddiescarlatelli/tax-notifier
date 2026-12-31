import os
import re
import sys

import pandas as pd

#companies that are not notified, the interface shows this list and the user can add or remove names
DEFAULT_EXCLUDED = ['AUTO ITALIA PETROPOLIS LTDA', 'EXPRESSO BRASILEIRO TRANSPORTES LTDA', 'A W ROSSI CIA LTDA',
                    'IMPERIAL COMERCIO E TRANSPORTE DE GAS LTDA', 'MOVEIS PEDRO II LTDA',
                    'INDUSTRIA E COMERCIO SAMOVEIS LTDA', 'TURP TRANSPORTE URBANO DE PETROPOLIS LTDA']


def treated_path(file):
    #the treated spreadsheet is saved next to the original, which is never changed
    base, ext = os.path.splitext(file)
    return f"{base}_tratada{ext or '.csv'}"


def normalize_name(name):
    #"  auto italia  petropolis ltda" and "AUTO ITALIA PETROPOLIS LTDA" are the same company
    return " ".join(str(name).split()).upper()


def clean_phone(value):
    #turns every phone number into a single string with only the digits, (21)91234-5678 becomes 21912345678
    #a number read as float ends with .0, which is taken out first so the 0 doesnt become a digit
    text = str(value).strip()
    if text.endswith('.0'):
        text = text[:-2]
    return re.sub(r'\D', '', text)


def treat_datasheet(file, excluded_names=DEFAULT_EXCLUDED):
    #prepares the spreadsheet that comes from the system for the sending and saves it as a new file
    #returns the path of the new file and how many rows were taken out in each step
    #every column is read as text so numbers dont become floats and empty columns dont break the fillna
    df = pd.read_csv(file, encoding="ISO-8859-1", sep=';', dtype=str).fillna('')
    stats = {"total": len(df)}

    #drops the empty 'Placa' values, as you can't know when the client will need to be notified
    has_plate = df['Placa'].str.strip() != ''
    stats["sem_placa"] = int((~has_plate).sum())
    df = df[has_plate]

    #drops the companies in the excluded list, the names are compared without extra spaces (also in the middle) and in capital letters
    excluded = {normalize_name(name) for name in excluded_names}
    listed = df['Nome'].apply(normalize_name).isin(excluded)
    stats["empresas"] = int(listed.sum())
    df = df[~listed].copy()

    #turns every phone number into a single string with no separations
    for col in ['TelRes', 'Fax ou Cel']:
        if col in df.columns:
            df[col] = df[col].apply(clean_phone)

    #drops repeated rows, with no paramater, because the same name can have different cars and the same plate can have different owners
    before = len(df)
    df = df.drop_duplicates(keep='last')
    stats["duplicadas"] = before - len(df)

    #sorts by the final digit of the 'Placa' column, the same as the auxiliary column with RIGHT() in Excel
    #the plate is cleaned first (spaces and the hyphen in ABC-1234), the old and the Mercosul plates (ABC1D23) both end with a digit
    #stable keeps the original order of the rows that have the same final digit
    df['Final'] = df['Placa'].str.strip().str.replace('-', '', regex=False).str[-1:]
    df = df.sort_values('Final', kind='stable').drop(columns='Final')

    stats["final"] = len(df)
    output = treated_path(file)
    df.to_csv(output, index=False, sep=';', encoding='ISO-8859-1')
    return output, stats


if __name__ == "__main__":
    #can still be used without the interface: python data-treatment.py "IPVA 2026.csv"
    output, stats = treat_datasheet(sys.argv[1])
    print(output, stats)
