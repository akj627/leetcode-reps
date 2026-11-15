"""AWS Lambda entry points. Terraform points the two functions at these.

    app.lambda_handler.api       every web request (API Gateway -> Lambda)
    app.lambda_handler.remind    the daily reminder (EventBridge Scheduler -> Lambda)

Mangum translates API Gateway's event into the ASGI calls FastAPI expects, and the
response back again, so main.py runs on Lambda unchanged.
"""
from mangum import Mangum

from .main import app
from .remind_cloud import handler as remind

# lifespan="off": the local startup step (create SQLite tables, sync JSON) doesn't apply on AWS
api = Mangum(app, lifespan="off")

__all__ = ["api", "remind"]
