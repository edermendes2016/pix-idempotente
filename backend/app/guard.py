"""Portão de entrada consultado a cada escrita: rate limit e ações do Oráculo (Redis)."""
import logging
import time

import redis

from .config import settings
from .errors import BusinessError

log = logging.getLogger("guard")
_redis = redis.Redis.from_url(settings.redis_url, socket_timeout=0.2, socket_connect_timeout=0.2)

THROTTLE_KEY = "oracle:throttle:{account}"  # valor = máximo de Pix por segundo para a conta


def redis_client() -> redis.Redis:
    return _redis


def check(client_id: str, account_id: int | None) -> None:
    """Fail-open se o Redis cair: o Postgres continua garantindo a consistência,
    só perdemos o rate limit por alguns instantes (decisão consciente, ver README)."""
    second = int(time.time())
    try:
        pipe = _redis.pipeline()
        pipe.incr(f"rl:client:{client_id}:{second}")
        pipe.expire(f"rl:client:{client_id}:{second}", 2)
        if account_id is not None:
            pipe.get(THROTTLE_KEY.format(account=account_id))
            pipe.incr(f"rl:acct:{account_id}:{second}")
            pipe.expire(f"rl:acct:{account_id}:{second}", 2)
        results = pipe.execute()
    except redis.RedisError as exc:  # pragma: no cover - depende de infraestrutura
        log.warning("redis indisponível, guard em fail-open: %s", exc)
        return

    if results[0] > settings.rate_limit_per_second:
        raise BusinessError(429, "RATE_LIMITED", "Muitas requisições por segundo para este cliente.")
    if account_id is not None and results[2] is not None:
        limit = int(results[2])
        if results[3] > limit:
            raise BusinessError(429, "THROTTLED_BY_ORACLE",
                                f"O Oráculo limitou esta conta a {limit} Pix por segundo.")
