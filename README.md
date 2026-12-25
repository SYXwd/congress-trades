# congress-trades

Stock trades reported by members of the US House, read from the [official public reports](https://disclosures-clerk.house.gov/FinancialDisclosure) about once an hour.

- `data/house-YEAR.json`: every trade report on the official list for that year, newest first, each with a link to the original.
- `data/checked.json`: when the official list was last looked at.
- `read_house.py`: the program that reads them.

Each report has a `status`: empty means it was read in full, `scan` means it is a scanned picture with no text, `check` means it did not read cleanly, and `later` means its file was not up yet. Open the link for those: nothing is dropped silently.

In a trade, `owner` is `SP` (spouse), `JT` (joint), `DC` (dependent child) or empty (the member). `type` is `P` (purchase), `S` (sale) or `E` (exchange). `low` and `high` are the reported dollar range. Dates are as written in the report, mistakes included.

Members have up to 45 days to report a trade. The original report is always the authority. By law these reports may not be used for commercial purposes, credit ratings or asking for money ([5 U.S.C. 13107](https://www.law.cornell.edu/uscode/text/5/13107)). Not investment advice.
