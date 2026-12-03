"""Punkt wejścia niezależnego procesu roboczego RQ Worker (`python -m backend.worker`).

Moduł uruchamia nasłuch na kolejce `coverage_tasks` i przetwarza zadania analizy
pokrycia kodu poza procesem serwera FastAPI. Automatycznie dobiera klasę workera:
- `rq.SimpleWorker` + `TimerDeathPenalty` w systemie Windows (`win32`, brak `os.fork()`
  oraz brak sygnału `signal.SIGALRM`),
- standardowy `rq.Worker` w systemach Unix/Linux (np. w kontenerze Docker).
"""

import logging
import sys
from collections.abc import Sequence

from redis import Redis
from redis.exceptions import RedisError
from rq import SimpleWorker, Worker
from rq.timeouts import TimerDeathPenalty

from backend.app.database import init_db
from backend.app.queue import COVERAGE_QUEUE_NAME, get_redis_connection, get_redis_url

_EXIT_OK = 0
_EXIT_REDIS_ERROR = 1

logger = logging.getLogger(__name__)


def _resolve_platform(platform: str | None) -> str:
    """Zwraca jawnie podaną nazwę platformy lub aktualną wartość `sys.platform`."""
    return platform if platform is not None else sys.platform


def select_worker_class(platform: str | None = None) -> type[Worker]:
    """Dobiera klasę workera RQ odpowiednią dla bieżącego systemu operacyjnego."""
    if _resolve_platform(platform) == "win32":
        return SimpleWorker
    return Worker


def create_worker(
    connection: Redis | None = None,
    queue_names: Sequence[str] = (COVERAGE_QUEUE_NAME,),
    *,
    platform: str | None = None,
) -> Worker:
    """Tworzy skonfigurowaną instancję workera RQ nasłuchującą na wskazanych kolejkach."""
    active_platform = _resolve_platform(platform)
    active_connection = connection if connection is not None else get_redis_connection()
    worker_cls = select_worker_class(active_platform)
    worker = worker_cls(queues=list(queue_names), connection=active_connection)

    if active_platform == "win32":
        # Jawne ustawienie TimerDeathPenalty gwarantuje działanie limitów czasu bez SIGALRM.
        worker.death_penalty_class = TimerDeathPenalty
    return worker


def run_worker(
    *,
    burst: bool = False,
    connection: Redis | None = None,
    queue_names: Sequence[str] = (COVERAGE_QUEUE_NAME,),
    platform: str | None = None,
) -> None:
    """Inicjalizuje bazę SQLite, weryfikuje połączenie z Redisem i uruchamia pętlę workera."""
    init_db()
    active_connection = connection if connection is not None else get_redis_connection()
    # Natychmiastowa weryfikacja dostępności brokera Redis przed uruchomieniem pętli nasłuchu.
    active_connection.ping()

    worker = create_worker(
        connection=active_connection,
        queue_names=queue_names,
        platform=platform,
    )
    logger.info(
        "Uruchamianie %s dla kolejki %s (Redis: %s).",
        type(worker).__name__,
        ", ".join(queue_names),
        get_redis_url(),
    )
    worker.work(burst=burst)


def main() -> int:
    """Główna funkcja CLI dla uruchomienia procesu `python -m backend.worker`."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    try:
        run_worker()
    except KeyboardInterrupt:
        logger.info("Zatrzymano proces RQ Worker na żądanie użytkownika.")
        return _EXIT_OK
    except (RedisError, OSError) as error:
        logger.error(
            "Nie udało się połączyć z serwerem Redis (%s): %s",
            get_redis_url(),
            error,
        )
        return _EXIT_REDIS_ERROR
    return _EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
