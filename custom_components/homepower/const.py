"""Constants for HomePower."""
DOMAIN = "homepower"
SIGNAL_UPDATE = "homepower_update"   # sent after every control cycle (the panel's live feed listens)

UPDATE_INTERVAL_S = 10

STORAGE_VERSION = 1
STORAGE_KEY = f"{DOMAIN}.config"
POWERCUTS_KEY = f"{DOMAIN}.powercuts"     # the network operators' lists as last read (#886); no postcode in it
LIGHTNING_KEY = f"{DOMAIN}.lightning"     # the lightning message the user was last told of (#1429); no place in it
WARNINGS_KEY = f"{DOMAIN}.warnings"       # the weather warnings as last read, and those the user was told of (#1358); no place in it
