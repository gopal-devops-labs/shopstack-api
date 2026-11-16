"""The API contract: the OpenAPI document generated from the code.

The generated document is committed as contract/openapi.json, and a test fails
when the code and the committed file differ. So every contract change shows up
in a pull request as a diff of that file, where reviewers (and, later, a CI
breaking-change check) can see it. Consumers such as shopstack-web pin a copy
of this file from a released tag and test against it.
"""

from __future__ import annotations

import json

from . import __version__
from .config import Settings
from .db import create_db_engine


def openapi_document() -> dict:
    from .main import create_app

    settings = Settings(database_url="sqlite://", log_format="text", app_version=__version__)
    engine = create_db_engine(settings.database_url)  # in-memory; never connected to
    try:
        return create_app(settings, engine=engine).openapi()
    finally:
        engine.dispose()


def openapi_json() -> str:
    return json.dumps(openapi_document(), indent=2, sort_keys=True) + "\n"
