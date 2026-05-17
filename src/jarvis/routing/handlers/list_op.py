import re
from typing import Optional, Any

def handle_list_op(text: str, ledger: Any, user_id: str = "default") -> Optional[str]:
    text = text.lower().strip()
    
    if re.search(r"what'?s on (my )?shopping list", text):
        items = ledger.shopping.active()
        return f"Here is your shopping list: {', '.join(items) if items else 'It is currently empty.'}"
        
    if re.search(r"what'?s in the (fridge|pantry)", text):
        loc = "fridge" if "fridge" in text else "pantry"
        items = ledger.inventory.list_all(location=loc)
        return f"In the {loc} you have: {', '.join(items) if items else 'Nothing found.'}"
        
    match = re.search(r"we'?re out of ([\w\s]+)", text)
    if match:
        item = match.group(1).strip()
        ledger.inventory.set(item, 0)
        ledger.shopping.add(item, urgent=True)
        return f"I've marked {item} as out of stock and added it to the shopping list."

    match = re.search(r"mark ([\w\s]+) as bought", text)
    if match:
        item = match.group(1).strip()
        ledger.shopping.complete(item)
        return f"Marked {item} as bought."
        
    match = re.search(r"how many ([\w\s]+)( do we have)?", text)
    if match:
        item = match.group(1).strip()
        qty = ledger.inventory.get(item)
        return f"You currently have {qty} of {item}."
        
    match = re.search(r"add (?:(\d+)\s+)?([\w\s]+) to (?:my )?shopping", text)
    if match:
        qty_str, item = match.group(1), match.group(2).strip()
        if qty_str: ledger.shopping.add(item, quantity=int(qty_str))
        else: ledger.shopping.add(item)
        return f"Added {qty_str + ' ' if qty_str else ''}{item} to shopping."

    return None
