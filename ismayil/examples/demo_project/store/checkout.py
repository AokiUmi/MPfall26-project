from .pricing import fetch_price, member_discount


def checkout_total(customer, quantity):
    if quantity < 1:
        raise ValueError("quantity must be positive")
    return (fetch_price() - member_discount(customer)) * quantity
