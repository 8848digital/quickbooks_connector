"""Constants shared by every module that calls QuickBooks Online."""

# Intuit serves minor version 75 for any request below 75 since 1 Aug 2025,
# so 75 is what every response already looks like. Keep it in one place.
MINOR_VERSION = 75
