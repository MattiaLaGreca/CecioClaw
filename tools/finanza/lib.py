"""
Finance Tracker Library - Core calculations and utilities.
Ported from lib.js (Node.js) to Python.

This module contains all pure calculation logic:
- CSV parsing and writing
- Financial calculations (annual, monthly, portfolio)
- Category validation and normalization
- Date normalization
- Investment cost basis and market value parsing
"""

import os
import json
from pathlib import Path
from datetime import datetime
from typing import Dict, List, Any, Optional, Tuple


# ============================================================================
# CONSTANTS
# ============================================================================

TRANSACTION_TYPES = {
    'INCOME': 'income',
    'EXPENSE': 'expense',
    'EXPECTED': 'expected',
    'INVESTED': 'invested'
}

CATEGORY_TYPES = {
    'INCOME': 'income',
    'EXPENSE': 'expense',
    'INVESTED': 'invested'
}

TYPE_LABELS = {
    'income': 'Entrata',
    'expense': 'Uscita',
    'expected': 'Attesa',
    'invested': 'Investimento'
}

TYPE_LABELS_PLURAL = {
    'income': 'Entrate',
    'expense': 'Uscite',
    'expected': 'Attese',
    'invested': 'Investimenti'
}

# Magic numbers configurabili
CONFIG = {
    'EMERGENCY_FUND_MONTHS': 6,
    'CONCENTRATION_RISK_THRESHOLD': 0.50,
    'REBALANCING_THRESHOLD_PCT': 5,
    'REBALANCING_TARGET_ALLOCATION': 0.30
}


def get_data_paths(base_dir: Optional[Path] = None) -> Dict[str, Path]:
    """
    Restituisce i percorsi ai file di dati.
    
    Args:
        base_dir: Directory base del progetto (default: cerca dalla root)
    
    Returns:
        Dict con chiavi 'csv', 'categories', 'state'
    """
    if base_dir is None:
        # Cerca la root del progetto (CecioClaw/)
        current = Path(__file__).resolve()
        for parent in current.parents:
            if (parent / 'config.yaml').exists():
                base_dir = parent
                break
        if base_dir is None:
            base_dir = Path.cwd()
    
    csv_path = base_dir / 'main_workspace' / 'data' / 'Contabilità' / 'transactions.csv'
    if (base_dir / 'main_workspace' / 'data' / 'Contabilità' / 'categories.json').exists():
        categories_path = base_dir / 'main_workspace' / 'data' / 'Contabilità' / 'categories.json'
    elif (base_dir / 'categories.json').exists():
        categories_path = base_dir / 'categories.json'
    elif (base_dir / 'tools' / 'finanza' / 'categories.json').exists():
        categories_path = base_dir / 'tools' / 'finanza' / 'categories.json'
    elif base_dir != Path.cwd() and not (base_dir / 'config.yaml').exists():
        categories_path = base_dir / 'main_workspace' / 'data' / 'Contabilità' / 'categories.json'
    else:
        categories_path = Path(__file__).parent / 'categories.json'
    state_path = base_dir / 'main_workspace' / 'data' / 'Contabilità' / 'state.json'
    
    return {
        'csv': csv_path,
        'categories': categories_path,
        'state': state_path
    }


# ============================================================================
# PARSING CSV
# ============================================================================

def parse_csv_line(line: str) -> List[str]:
    """
    Parse a single CSV line respecting quoted fields.
    
    Args:
        line: CSV line string
    
    Returns:
        List of fields
    """
    fields = []
    current = ''
    in_quotes = False
    
    for char in line:
        if char == '"':
            in_quotes = not in_quotes
        elif char == ',' and not in_quotes:
            fields.append(current.strip())
            current = ''
        else:
            current += char
    
    fields.append(current.strip())
    return fields


def load_csv(csv_path: Path) -> Dict[str, Any]:
    """
    Load and parse transactions CSV.
    
    Args:
        csv_path: Path to transactions.csv
    
    Returns:
        Dict with 'header' and 'transactions' (list of dicts)
    
    Raises:
        FileNotFoundError: If CSV doesn't exist
    """
    if not csv_path.exists():
        raise FileNotFoundError(f"CSV not found: {csv_path}")
    
    csv_content = csv_path.read_text(encoding='utf-8')
    
    # Remove BOM if present
    if csv_content.startswith('\ufeff'):
        csv_content = csv_content[1:]
    
    lines = [l for l in csv_content.splitlines() if l.strip()]
    lines = [l for l in lines if l.strip('\n')]  # Remove empty lines
    
    if not lines:
        return {'header': '', 'transactions': []}
    
    header = lines[0]
    transactions = []
    
    for line in lines[1:]:  # Skip header
        fields = parse_csv_line(line)
        if len(fields) >= 6:
            id_str, date_str_raw, tipo, categoria, importo_str, descrizione = fields
            
            normalized_date = normalize_date(date_str_raw.strip())
            if not normalized_date:
                normalized_date = date_str_raw.strip()
            
            transactions.append({
                'id': int(id_str),
                'data': normalized_date,
                'tipo': tipo.strip(),
                'categoria': normalize_category(categoria.strip()),
                'importo': float(importo_str) if importo_str else 0,
                'descrizione': (descrizione or '').strip().strip('"')
            })
    
    return {'header': header, 'transactions': transactions}


# ============================================================================
# CALCULATIONS
# ============================================================================

def calc_annual_data(transactions: List[Dict]) -> Dict[str, Dict]:
    """
    Calculate annual aggregated data.
    
    Args:
        transactions: List of transaction dicts
    
    Returns:
        Dict {year: {entrate, uscite, net, inv_*}}
    """
    annual = {}
    
    for tx in transactions:
        year = int(tx['data'].split('-')[0])
        
        if year not in annual:
            annual[year] = {'entrate': 0, 'uscite': 0}
        
        if tx['tipo'] == 'income':
            annual[year]['entrate'] += tx['importo']
        elif tx['tipo'] == 'expense':
            annual[year]['uscite'] += tx['importo']
        elif tx['tipo'] == 'invested':
            platform = f"inv_{tx['categoria'].lower().replace(' ', '_')}"
            annual[year][platform] = annual[year].get(platform, 0) + tx['importo']
    
    # Calculate net per year
    for year in annual:
        inv_total = sum(v for k, v in annual[year].items() if k.startswith('inv_'))
        annual[year]['net'] = round2(annual[year]['entrate'] - annual[year]['uscite'] - inv_total)
    
    return annual


def calc_monthly_stats(transactions: List[Dict]) -> Dict[str, Dict]:
    """
    Calculate monthly aggregated stats.
    
    Args:
        transactions: List of transaction dicts
    
    Returns:
        Dict {YYYY-MM: {income, expense, invested, expected, net}}
    """
    monthly = {}
    
    for tx in transactions:
        year = int(tx['data'].split('-')[0])
        month = str(int(tx['data'].split('-')[1])).zfill(2)
        mk = f"{year}-{month}"
        
        if mk not in monthly:
            monthly[mk] = {'income': 0, 'expense': 0, 'invested': 0, 'expected': 0}
        
        if tx['tipo'] == 'income':
            monthly[mk]['income'] += tx['importo']
        elif tx['tipo'] == 'expense':
            monthly[mk]['expense'] += tx['importo']
        elif tx['tipo'] == 'invested':
            monthly[mk]['invested'] += tx['importo']
        elif tx['tipo'] == 'expected':
            monthly[mk]['expected'] += tx['importo']
    
    # Calculate net per month
    for mk in monthly:
        m = monthly[mk]
        m['net'] = round2(m['income'] - m['expense'] - m['invested'])
    
    return monthly


def calc_expenses_by_category(transactions: List[Dict]) -> Dict[str, float]:
    """
    Calculate total expenses per category.
    
    Args:
        transactions: List of transaction dicts
    
    Returns:
        Dict {category: total_expense}
    """
    by_cat = {}
    
    for tx in transactions:
        if tx['tipo'] == 'expense':
            by_cat[tx['categoria']] = round2(by_cat.get(tx['categoria'], 0) + tx['importo'])
    
    return by_cat


def calc_cash_balance(transactions: List[Dict], offset_base: float = 0) -> float:
    """
    Calculate cash balance.
    
    Args:
        transactions: List of transaction dicts
        offset_base: Base cash offset (default 0)
    
    Returns:
        Cash balance as float
    """
    total_income = sum(tx['importo'] for tx in transactions if tx['tipo'] == 'income')
    total_expense = sum(tx['importo'] for tx in transactions if tx['tipo'] == 'expense')
    total_invested = sum(tx['importo'] for tx in transactions if tx['tipo'] == 'invested')
    
    return round2(offset_base + total_income - total_expense - total_invested)


def calc_emergency_fund(monthly_stats: Dict, cash_balance: float) -> Optional[float]:
    """
    Calculate emergency fund coverage in months.
    
    Args:
        monthly_stats: Dict from calc_monthly_stats
        cash_balance: Current cash balance
    
    Returns:
        Months of coverage, or None if insufficient data
    """
    months = [m for m in monthly_stats.values() if m['expense'] > 0]
    if not months or cash_balance <= 0:
        return None
    
    avg_monthly_expense = sum(m['expense'] for m in months) / len(months)
    return round2(cash_balance / avg_monthly_expense)


def calc_cash_allocation(cash_balance: float, total_market_value: float) -> float:
    """
    Calculate cash allocation percentage.
    
    Args:
        cash_balance: Current cash balance
        total_market_value: Total investment market value
    
    Returns:
        Cash allocation percentage
    """
    if total_market_value <= 0:
        return 100.0 if cash_balance > 0 else 0
    
    total = cash_balance + total_market_value
    return round2((cash_balance / total) * 100)


def calc_investment_pl(investment_values: Dict[str, float], cost_basis_by_platform: Dict[str, float]) -> Dict[str, Dict]:
    """
    Calculate P&L for each investment platform.
    
    Args:
        investment_values: {platform: market_value}
        cost_basis_by_platform: {platform: cost_basis}
    
    Returns:
        Dict {platform: {marketValue, costBasis, pl, pl_pct}}
    """
    pl = {}
    for platform, market_value in investment_values.items():
        cost_basis = cost_basis_by_platform.get(platform, 0)
        if cost_basis > 0:
            pl[platform] = {
                'marketValue': round2(market_value),
                'costBasis': round2(cost_basis),
                'pl': round2(market_value - cost_basis),
                'pl_pct': round2(((market_value - cost_basis) / cost_basis) * 100)
            }
        else:
            pl[platform] = {
                'marketValue': round2(market_value),
                'costBasis': 0,
                'pl': 0,
                'pl_pct': None
            }
    return pl


def calc_concentration_risk(investment_values: Dict[str, float]) -> List[Dict]:
    """
    Calculate concentration risk alerts.
    
    Args:
        investment_values: {platform: market_value}
    
    Returns:
        List of alert dicts for platforms >50% allocation
    """
    total = sum(investment_values.values())
    if total <= 0:
        return []
    
    alerts = []
    for platform, value in investment_values.items():
        pct_share = (value / total) * 100
        if pct_share > 50:
            alerts.append({
                'platform': platform,
                'pctShare': round2(pct_share),
                'warning': f"{platform}: {pct_str(pct_share)} del portafoglio"
            })
    return alerts


def calc_expected_total(transactions: List[Dict]) -> float:
    """
    Sum of all expected (pending) transactions.
    
    Args:
        transactions: List of transaction dicts
    
    Returns:
        Total expected amount
    """
    return round2(sum(tx['importo'] for tx in transactions if tx['tipo'] == 'expected'))


def calc_investment_cost_basis(transactions: List[Dict]) -> Dict[str, float]:
    """
    Calculate cost basis per platform from invested transactions.
    
    Args:
        transactions: List of transaction dicts
    
    Returns:
        Dict {platform: total_cost}
    """
    cost = {}
    for tx in transactions:
        if tx['tipo'] == 'invested':
            platform = tx['categoria'].lower().replace(' ', '_')
            cost[platform] = round2(cost.get(platform, 0) + tx['importo'])
    return cost


def parse_market_values_from_state(state: Dict) -> Dict[str, float]:
    """
    Extract market values from state.json.
    
    Args:
        state: Parsed state.json dict
    
    Returns:
        Dict {platform: market_value}
    """
    values = {}
    resoconti = state.get('resoconti', {})
    
    for key, val in resoconti.items():
        if key.startswith('saldo_') and key.endswith('_attuale') and isinstance(val, list) and val:
            platform = key[6:-8]  # Remove 'saldo_' and '_attuale'
            values[platform] = val[-1].get('value', 0)
    
    return values


def get_portfolio_snapshot(
    transactions: List[Dict],
    state: Dict,
    offset_base: float = 0,
    moneyfarm_offset: float = 0
) -> Dict[str, Any]:
    """
    Calculate complete portfolio snapshot.
    
    Args:
        transactions: List of transaction dicts
        state: Parsed state.json dict
        offset_base: Base cash offset
        moneyfarm_offset: MoneyFarm cost basis offset
    
    Returns:
        Dict with complete portfolio snapshot
    """
    # Base calculations
    cash_balance = calc_cash_balance(transactions, offset_base)
    monthly_stats = calc_monthly_stats(transactions)
    investment_cost_basis = calc_investment_cost_basis(transactions)
    investment_market_values = parse_market_values_from_state(state)
    
    # Derive cost basis with moneyfarm offset
    cost_basis = dict(investment_cost_basis)
    if moneyfarm_offset > 0:
        cost_basis['moneyfarm'] = round2(cost_basis.get('moneyfarm', 0) + moneyfarm_offset)
    
    investment_pl = calc_investment_pl(investment_market_values, cost_basis)
    emergency_fund = calc_emergency_fund(monthly_stats, cash_balance)
    total_market_value = round2(sum(investment_market_values.values()))
    expected_total = calc_expected_total(transactions)
    
    return {
        'cashBalance': round2(cash_balance),
        'monthlyStats': monthly_stats,
        'investmentCostBasis': cost_basis,
        'investmentMarketValues': investment_market_values,
        'investmentPL': investment_pl,
        'emergencyFund': emergency_fund,
        'totalMarketValue': total_market_value,
        'expectedTotal': expected_total
    }


# ============================================================================
# DATE HELPERS
# ============================================================================

def normalize_date(date_str: str) -> Optional[str]:
    """
    Normalize date string to YYYY-MM-DD format.
    
    Supports:
    - ISO: YYYY-MM-DD
    - Italian: GG/MM/AAAA or DD-MM-YYYY
    
    Args:
        date_str: Date string to normalize
    
    Returns:
        Normalized date string (YYYY-MM-DD) or None if invalid
    """
    if not date_str:
        return None
    
    # ISO: YYYY-MM-DD
    import re
    iso_match = re.match(r'^(\d{4})-(\d{1,2})-(\d{1,2})$', date_str)
    if iso_match:
        y, m, d = int(iso_match.group(1)), int(iso_match.group(2)), int(iso_match.group(3))
        try:
            date_obj = datetime(y, m, d)
            return date_obj.strftime('%Y-%m-%d')
        except ValueError:
            return None
    
    # Italian: GG/MM/AAAA or DD-MM-YYYY
    it_match = re.match(r'^(\d{1,2})[/\-](\d{1,2})[/\-](\d{4})$', date_str)
    if it_match:
        d, m, y = int(it_match.group(1)), int(it_match.group(2)), int(it_match.group(3))
        try:
            date_obj = datetime(y, m, d)
            return date_obj.strftime('%Y-%m-%d')
        except ValueError:
            return None
    
    return None


def get_current_month_key() -> str:
    """
    Get current month key (YYYY-MM).
    
    Returns:
        Current month key
    """
    today = datetime.now()
    return f"{today.year}-{str(today.month).zfill(2)}"


def get_previous_month_key(current_month_key: str) -> str:
    """
    Calculate previous month key.
    
    Args:
        current_month_key: Current month in YYYY-MM format
    
    Returns:
        Previous month key
    """
    parts = current_month_key.split('-')
    year = int(parts[0])
    month = int(parts[1])
    
    month -= 1
    if month == 0:
        month = 12
        year -= 1
    
    return f"{year}-{str(month).zfill(2)}"


# ============================================================================
# CSV WRITING
# ============================================================================

def build_csv_line(tx: Dict[str, Any]) -> str:
    """
    Build a CSV line from a transaction dict.
    
    Args:
        tx: Transaction dict with keys: id, data, tipo, categoria, importo, descrizione
    
    Returns:
        CSV line string
    """
    desc = tx.get('descrizione', '') or ''
    if ',' in desc or '"' in desc or '\n' in desc:
        desc = f'"{desc.replace(chr(34), chr(34)+chr(34))}"'
    
    return f"{tx['id']},{tx['data']},{tx['tipo']},{tx['categoria']},{tx['importo']:.2f},{desc}"


def write_transactions_csv(csv_path: Path, header_line: str, transactions: List[Dict[str, Any]]) -> None:
    """
    Write transactions to CSV atomically.
    
    Args:
        csv_path: Path to CSV file
        header_line: Header line string
        transactions: List of transaction dicts
    
    Raises:
        IOError: If write fails
    """
    tmp_path = csv_path.with_suffix('.csv.tmp')
    
    try:
        output_lines = [header_line] + [build_csv_line(tx) for tx in transactions]
        csv_content = '\n'.join(output_lines) + '\n'
        csv_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path.write_text(csv_content, encoding='utf-8')
        
        # Atomic replace (rename fails on Windows if dest exists)
        tmp_path.replace(csv_path)
    except Exception as e:
        # Cleanup tmp file if exists
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise IOError(f"Cannot write CSV: {e}")


# ============================================================================
# CATEGORY HELPERS
# ============================================================================

def normalize_category(cat: str) -> str:
    """
    Normalize category name: unifies spaces/hyphens to underscores.
    
    Args:
        cat: Category name
    
    Returns:
        Normalized category name
    """
    return str(cat).lower().replace('-', '_').replace(' ', '_')


def format_category(cat: str) -> str:
    """
    Format normalized category for human output.
    
    Args:
        cat: Normalized category name (with underscores)
    
    Returns:
        Formatted category name (with spaces)
    """
    return str(cat).replace('_', ' ')


def get_effective_type(categoria: str, categories: Dict) -> Optional[str]:
    """
    Determine effective type from a category name.
    
    Args:
        categoria: Category name
        categories: Parsed categories.json {income: [...], expense: [...], invested: [...]}
    
    Returns:
        'income', 'expense', or None if not found
    """
    norm_cat = normalize_category(categoria)
    cats = categories.get('categories', categories)
    
    if cats.get('income') and any(normalize_category(c) == norm_cat for c in cats['income']):
        return 'income'
    if cats.get('expense') and any(normalize_category(c) == norm_cat for c in cats['expense']):
        return 'expense'
    
    return None


def validate_category(categoria: str, tipo: str, categories: Dict) -> bool:
    """
    Validate a category for a transaction type.
    
    Args:
        categoria: Category to validate
        tipo: Transaction type (income, expense, expected, invested)
        categories: Parsed categories.json
    
    Returns:
        True if valid
    
    Raises:
        ValueError: If category is invalid
    """
    if not categoria or not isinstance(categoria, str):
        raise ValueError('Categoria non specificata')
    
    norm_cat = normalize_category(categoria)
    cats = categories.get('categories', categories)
    valid_cats = []
    
    if tipo == 'income':
        valid_cats = cats.get('income', [])
    elif tipo == 'expense':
        valid_cats = cats.get('expense', [])
    elif tipo == 'expected':
        # Expected can be income or expense
        valid_cats = list(cats.get('income', []) + cats.get('expense', []))
    elif tipo == 'invested':
        valid_cats = cats.get('invested', [])
    
    normalized_valid = [normalize_category(c) for c in valid_cats]
    if norm_cat not in normalized_valid:
        disponibili = ', '.join(valid_cats)
        raise ValueError(f'Categoria "{categoria}" non valida per {tipo}. Disponibili: {disponibili}')
    
    return True


def validate_amount(importo: Any) -> bool:
    """
    Validate transaction amount.
    
    Args:
        importo: Amount to validate
    
    Returns:
        True if valid
    
    Raises:
        ValueError: If amount is invalid
    """
    num = float(importo)
    if num <= 0:
        raise ValueError(f'Importo non valido: "{importo}" (deve essere > 0)')
    return True


# ============================================================================
# UTILITIES
# ============================================================================

def round2(num: float) -> float:
    """Round to 2 decimal places."""
    return round(num, 2)


def fmt_euro(num: float) -> str:
    """Format number as Euro currency string."""
    if num is None:
        return '€0.00'
    sign = '-' if num < 0 else ''
    abs_val = abs(num)
    return f"{sign}€{abs_val:,.2f}".replace(',', ' ').replace('.', ',')


def pct_str(num: float) -> str:
    """Format number as percentage string."""
    return f"{num:.1f}%"
