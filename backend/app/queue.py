"""Konfiguracja połączenia z Redisem oraz obsługa kolejki zadań RQ.

Moduł odpowiada za:
- odczyt adresu brokera Redis ze zmiennej środowiskowej `REDIS_URL`,
- tworzenie klienta Redis kompatybilnego z RQ (`decode_responses=False`),
- budowanie instancji kolejki `coverage_tasks`,
- bezpieczne zlecanie zadania `run_coverage_analysis(analysis_id, repo_url)`
  z opakowaniem błędów komunikacji w domenowy wyjątek `QueueUnavailableError`.
"""

import os

from redis import Redis
from redis.exceptions import RedisError
from rq import Queue
from rq.job import Job

from backend.app.tasks import run_coverage_analysis

DEFAULT_REDIS_URL = "redis://localhost:6379/0"
COVERAGE_QUEUE_NAME = "coverage_tasks"
# Limit RQ (240 s) pokrywa instalację zależności (120 s), analizę w sandboxie (60 s)
# oraz margines na klonowanie i zapis statusu FAILED w bazie SQLite.
DEFAULT_JOB_TIMEOUT_SECONDS = 240
_REDIS_SOCKET_TIMEOUT_SECONDS = 5


class QueueUnavailableError(RuntimeError):
    """Zgłaszany, gdy broker Redis lub kolejka RQ są niedostępne."""


def get_redis_url() -> str:
    """Zwraca adres URL serwera Redis ze zmiennej `REDIS_URL` lub wartość domyślną."""
    raw = os.getenv("REDIS_URL", "").strip()
    return raw if raw else DEFAULT_REDIS_URL


def get_redis_connection(redis_url: str | None = None) -> Redis:
    """Tworzy klienta Redis z `decode_responses=False` wymaganym przez serializację RQ."""
    target_url = redis_url.strip() if redis_url and redis_url.strip() else get_redis_url()
    return Redis.from_url(
        target_url,
        decode_responses=False,
        socket_connect_timeout=_REDIS_SOCKET_TIMEOUT_SECONDS,
        socket_timeout=_REDIS_SOCKET_TIMEOUT_SECONDS,
    )


def get_coverage_queue(connection: Redis | None = None) -> Queue:
    """Zwraca instancję kolejki RQ `coverage_tasks` powiązaną z połączeniem Redis."""
    active_connection = connection if connection is not None else get_redis_connection()
    return Queue(name=COVERAGE_QUEUE_NAME, connection=active_connection)


def enqueue_coverage_analysis(
    analysis_id: str,
    repo_url: str,
    *,
    queue: Queue | None = None,
) -> Job:
    """Wstawia zadanie analizy pokrycia kodu do kolejki RQ i zwraca obiekt `Job`.

    Parametr `queue` umożliwia wstrzyknięcie kolejki (np. opartej o `FakeRedis`)
    w testach automatycznych bez uruchamiania zewnętrznego serwera Redis.
    """
    try:
        active_queue = queue if queue is not None else get_coverage_queue()
        return active_queue.enqueue(
            run_coverage_analysis,
            analysis_id,
            repo_url,
            job_id=analysis_id,
            job_timeout=DEFAULT_JOB_TIMEOUT_SECONDS,
        )
    except (RedisError, OSError) as error:
        raise QueueUnavailableError(
            "Nie udało się zlecić zadania do kolejki Redis — broker zadań jest niedostępny."
        ) from error
