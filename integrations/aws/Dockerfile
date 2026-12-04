FROM public.ecr.aws/lambda/python:3.12

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY tradevidy ${LAMBDA_TASK_ROOT}/tradevidy
COPY integrations/aws/lambda_handler.py ${LAMBDA_TASK_ROOT}/lambda_handler.py

ENV TRADEVIDY_CLOUD=true \
    TRADEVIDY_DB_PATH=:memory: \
    TRADEVIDY_PLATFORM=aws-lambda

CMD ["lambda_handler.handler"]
