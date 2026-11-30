"""D3 history integration boundary; the superseded mirror verifier is removed.

Current canonical decoding belongs to Memory._read_ref. H0/H1/H2/H3 history
integration is separately released; no legacy store is read or adopted here.
"""
from .errors import ADPError


def storage_context(memory):
    raise ADPError("Current single-store historical integration requires Issue #76 D3 release")


def object_inventory(memory, identifiers):
    raise ADPError("Current single-store historical integration requires Issue #76 D3 release")


def verify(memory, heads, expected):
    raise ADPError("Current single-store historical integration requires Issue #76 D3 release")


def combine(first, second):
    raise ADPError("Current single-store historical integration requires Issue #76 D3 release")
