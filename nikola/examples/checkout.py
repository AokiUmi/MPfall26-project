DISCOUNTS = {"member": 5}


def fetch_price(item):
    raise RuntimeError(f"Pricing service unavailable for {item}")


def member_discount(customer):
    return DISCOUNTS.get(customer, 0)


def checkout_total(item, customer):
    return fetch_price(item) - member_discount(customer)
