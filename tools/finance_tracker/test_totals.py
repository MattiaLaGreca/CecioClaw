import csv
from collections import defaultdict
from datetime import datetime

csv_path = r"c:\Users\matti\Desktop\CecioClaw\main_workspace\data\Contabilità\transactions.csv"

# Dictionary to hold totals per month and per year
totals = defaultdict(lambda: {"income": 0.0, "expense": 0.0, "invested": 0.0})
yearly_totals = defaultdict(lambda: {"income": 0.0, "expense": 0.0, "invested": 0.0})

try:
    with open(csv_path, mode='r', encoding='utf-8') as file:
        reader = csv.DictReader(file, skipinitialspace=True)
        # Strip whitespace from fieldnames
        reader.fieldnames = [field.strip() for field in reader.fieldnames] if reader.fieldnames else None
        
        for row in reader:
            # Extract year-month from data
            try:
                date_obj = datetime.strptime(row['data'].strip(), '%Y-%m-%d')
                month_key = date_obj.strftime('%Y-%m')
                year_key = date_obj.strftime('%Y')
            except ValueError:
                continue # Skip rows with invalid date formats
            
            tipo = row['tipo'].strip()
            try:
                importo = float(row['importo'].strip())
            except ValueError:
                continue
                
            if tipo == 'income':
                totals[month_key]['income'] += importo
                yearly_totals[year_key]['income'] += importo
            elif tipo == 'expense':
                totals[month_key]['expense'] += importo
                yearly_totals[year_key]['expense'] += importo
            elif tipo == 'invested':
                totals[month_key]['invested'] += importo
                yearly_totals[year_key]['invested'] += importo

    print(f"{'Mese':<10} | {'Entrate (€)':<15} | {'Uscite (€)':<15} | {'Investiti (€)':<15} | {'Netto (€)':<15}")
    print("-" * 80)
    
    for month in sorted(totals.keys()):
        income = totals[month]['income']
        expense = totals[month]['expense']
        invested = totals[month]['invested']
        netto = income - expense - invested
        print(f"{month:<10} | {income:<15.2f} | {expense:<15.2f} | {invested:<15.2f} | {netto:<15.2f}")
        
    print("\n" + "=" * 80 + "\n")
    print(f"{'Anno':<10} | {'Entrate (€)':<15} | {'Uscite (€)':<15} | {'Investiti (€)':<15} | {'Netto (€)':<15}")
    print("-" * 80)
    
    for year in sorted(yearly_totals.keys()):
        income = yearly_totals[year]['income']
        expense = yearly_totals[year]['expense']
        invested = yearly_totals[year]['invested']
        netto = income - expense - invested
        print(f"{year:<10} | {income:<15.2f} | {expense:<15.2f} | {invested:<15.2f} | {netto:<15.2f}")
        
except FileNotFoundError:
    print(f"Errore: il file {csv_path} non è stato trovato.")
