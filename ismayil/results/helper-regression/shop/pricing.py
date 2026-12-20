
def fetch_price(item):
    raise RuntimeError("would call the network")


def apply_discount(total, code):
    if code == "HALF":
        return total / 2
    return total


def calculate_total(items, code=None):
    total = 0
    for name, quantity in items:
        if quantity <= 0:
            raise ValueError("quantity must be positive")
        total += fetch_price(name) * quantity
    return apply_discount(total, code)
