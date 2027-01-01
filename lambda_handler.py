"""AWS Lambda entry point (Function URL, payload v2) via Mangum.

The ritual endpoints can run stateless: the browser carries transcript/cards and
an opaque quiz ticket, so a cold Lambda container mid-ritual never loses state.
"""
from mangum import Mangum

from app.main import app

handler = Mangum(app, lifespan="off")
