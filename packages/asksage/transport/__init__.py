"""Ask Sage's native query lane, discovered by the gateway."""

from .transport import QueryTransport

TRANSPORTS = {"asksage_query": QueryTransport}
