"""One handler per kind of entry (``entity_type``).

To teach the add-on a new kind of entry (a later wave) you add ONE file here and
ONE line below.  Nothing else changes: the table, the sync route and the browser
queue are shared by every kind.

Nothing in this package imports the ERP when it is loaded (each handler does that
inside its ``post`` function), so ``import blueprints.offline_sync`` stays light
enough for the PythonAnywhere check tool, which has only Flask and requests.
"""
from . import payment_promise
from .base import Posted, Rejected

# entity_type -> function(entry, user) -> Posted | Rejected
HANDLERS = {
    "payment_promise": payment_promise.post,
}

__all__ = ["HANDLERS", "Posted", "Rejected"]
