"""Retired closed M1–M6 qualifier; historical implementation is source-pinned.

The 193/211 inventories, original seals and recorded outcomes remain unchanged.
The implementation at 2627d57 is retrievable from Git. It cannot qualify the clean
single-store cutover. Use qualify_m7.py with CURRENT_CORE_TEST_INVENTORY.json for
released D2 core controls only; full product qualification remains NOTRUN.
"""


def preflight():
    raise ValueError("Historical mirror/migration qualifier RETIRED for current storage; no historical PASS is transferred")


def main():
    preflight()


if __name__ == "__main__":
    raise SystemExit(main())
