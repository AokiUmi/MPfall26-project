def fetch_price():
    raise RuntimeError("External pricing service is unavailable")


def member_discount(customer):
    return 5 if customer == "member" else 0
