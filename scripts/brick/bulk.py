"""Verify the guest read of 5,100 lines against the checkout, including every line number."""

import json
import sys

from verify_vm import bulk

if __name__ == "__main__":
    print(json.dumps(bulk(sys.argv[1])))
