"""AWS Lambda handler (container image) for TradeVidy.

Build with integrations/aws/Dockerfile, then schedule it with EventBridge:

    rate(1 hour)

Environment variables are the same as the engine, plus:

    TRADEVIDY_CLOUD=true
    TRADEVIDY_PLATFORM=aws-lambda
    TRADEVIDY_DB_PATH=:memory:
"""

from __future__ import annotations


def handler(event, context):  # noqa: ANN001, ARG001
    from tradevidy.engine import main

    code = main(["--once"])
    return {"statusCode": 200 if code == 0 else 500, "body": f"engine exit={code}"}
