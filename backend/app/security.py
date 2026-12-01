"""Assinatura de requisições (opcional): o cliente envia
   X-Timestamp: <epoch>   X-Signature: hex(HMAC-SHA3-256(chave, f"{timestamp}.{metodo}.{path}.{corpo}"))
Protege contra adulteração e replay fora da janela de 5 minutos. Em produção a
chave é por cliente e fica no Secrets Manager; o transporte é TLS 1.3 (com troca
de chaves híbrida pós-quântica onde o ALB/CloudFront suportar) e, se quiser,
mTLS no API Gateway/ALB.
"""
import hashlib
import hmac
import time

from fastapi import Request

from .config import settings
from .errors import BusinessError

MAX_SKEW_SECONDS = 300


def compute_signature(key: str, timestamp: str, method: str, path: str, body: bytes) -> str:
    message = f"{timestamp}.{method.upper()}.{path}.".encode() + body
    return hmac.new(key.encode(), message, hashlib.sha3_256).hexdigest()


async def verify_request_signature(request: Request) -> None:
    key = settings.request_signing_key
    if not key:
        return
    timestamp = request.headers.get("X-Timestamp", "")
    signature = request.headers.get("X-Signature", "")
    if not timestamp.isdigit() or abs(time.time() - int(timestamp)) > MAX_SKEW_SECONDS:
        raise BusinessError(401, "BAD_TIMESTAMP", "X-Timestamp ausente ou fora da janela.")
    body = await request.body()
    expected = compute_signature(key, timestamp, request.method, request.url.path, body)
    if not hmac.compare_digest(expected, signature):
        raise BusinessError(401, "BAD_SIGNATURE", "Assinatura da requisição inválida.")
