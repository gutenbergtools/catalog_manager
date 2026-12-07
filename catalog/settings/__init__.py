from .common import *
from .common import _sync_pg_env

try:
    from .local_settings import *
except ImportError:
    pass

# libgutenberg reads PG* from the environment, so re-sync after local_settings
# has had a chance to override DATABASES.
_sync_pg_env()
