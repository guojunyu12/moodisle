"""Shared tier limits and checkout products for the web storefront."""
TIERS = {
    'free': dict(name='Free', credits=1000, capacity=500, rpm=20, price=0),
    'hobby': dict(name='Hobby', credits=10000, capacity=2000, rpm=60, price=19.9),
    'pro': dict(name='Pro', credits=50000, capacity=10000, rpm=200, price=59),
    'scale': dict(name='Scale', credits=250000, capacity=50000, rpm=600, price=199),
}

def tier(plan):
    return TIERS.get(plan, TIERS['free'])

PRODUCTS = {}
for key, details in TIERS.items():
    for interval in ('month', 'year') if key != 'free' else ('month',):
        sku = key if key == 'free' else key+'_'+interval
        PRODUCTS[sku] = dict(details, id=sku, tier=key, interval=interval, currency='CNY',
                             price=round(details['price']*(10 if interval=='year' else 1),2))
for key,credits,price in [('pack_3k',3000,5),('pack_15k',15000,20),('pack_50k',50000,50)]:
    PRODUCTS[key]=dict(id=key,name='Credit pack',credits=credits,price=price,currency='USD',interval='once')

SUBSCRIPTIONS = {}
for name, monthly_price in [('hobby',3),('pro',9),('scale',29)]:
    for period in ('month','year'):
        sku='sub_'+name+'_'+period
        SUBSCRIPTIONS[sku]=dict(PRODUCTS[name+'_'+period],id=sku,currency='USD',
                                price=monthly_price*(10 if period=='year' else 1),subscription=True)

# Older checkout sessions and their signed events remain valid.
LEGACY={
    'hobby':dict(PRODUCTS['hobby_month'],id='hobby',subscription=True),
    'pack':dict(id='pack',name='Credit pack',credits=1000,price=9.9,currency='CNY',interval='once'),
}

def product(sku):
    return PRODUCTS.get(sku) or SUBSCRIPTIONS.get(sku) or LEGACY.get(sku)
