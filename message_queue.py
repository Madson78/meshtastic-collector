"""Очередь отправки сообщений с минимальным интервалом между отправками.

Прошивка Meshtastic ограничивает TEXT_MESSAGE_APP с телефона одной отправкой
в 2 секунды (PhoneAPI.cpp, TWO_SECONDS_MS) и отвечает RATE_LIMIT_EXCEEDED,
если сообщения приходят чаще. Очередь повторяет это ограничение на своей
стороне: первое сообщение уходит сразу, последующие — с задержкой.
"""

import queue
import threading
import time
from typing import Any, Callable, Dict, Optional


class SendQueue:
    def __init__(self, min_interval: float = 2.0, name: str = "MessageSendQueue"):
        self.min_interval = float(min_interval)
        self.name = name
        self._queue: "queue.Queue[Optional[tuple]]" = queue.Queue()
        self._lock = threading.Lock()
        self._last_sent = 0.0
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()

    def _ensure_worker(self):
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, daemon=True, name=self.name)
            self._thread.start()

    def _run(self):
        while not self._stop.is_set():
            item = self._queue.get()
            if item is None:
                self._queue.task_done()
                break

            job, result_queue = item
            with self._lock:
                delay = self.min_interval - (time.monotonic() - self._last_sent)

            if delay > 0 and self._stop.wait(delay):
                if result_queue is not None:
                    result_queue.put({'ok': False, 'error': 'send queue stopped'})
                self._queue.task_done()
                continue

            try:
                result = job()
                if not isinstance(result, dict):
                    result = {'ok': True, 'result': result}
            except Exception as exc:  # noqa: BLE001 - ошибка отправки должна вернуться вызывающему
                result = {'ok': False, 'error': str(exc)}

            with self._lock:
                self._last_sent = time.monotonic()

            if result_queue is not None:
                try:
                    result_queue.put(result, timeout=1)
                except queue.Full:
                    pass
            self._queue.task_done()

    def enqueue(self, job: Callable[[], Any], wait: bool = True,
                timeout: float = 30.0) -> Dict[str, Any]:
        """
        Ставит отправку в очередь.

        wait=True  — ждёт результата (как обычный вызов отправки).
        wait=False — возвращает сразу; используется для повторов по NAK, чтобы
                     не блокировать поток приёма пакетов.
        """
        self._ensure_worker()
        result_queue: Optional[queue.Queue] = queue.Queue(maxsize=1) if wait else None
        self._queue.put((job, result_queue))

        if not wait:
            return {'ok': True, 'queued': True}

        try:
            return result_queue.get(timeout=timeout)
        except queue.Empty:
            return {'ok': False, 'error': 'send queue timeout', 'queued': True}

    def status(self) -> Dict[str, Any]:
        with self._lock:
            return {
                'running': bool(self._thread and self._thread.is_alive()),
                'queued': self._queue.qsize(),
                'min_interval': self.min_interval,
                'since_last_send': round(time.monotonic() - self._last_sent, 2) if self._last_sent else None,
            }

    def stop(self):
        self._stop.set()
        self._queue.put(None)
        thread = self._thread
        if thread and thread.is_alive():
            thread.join(timeout=2)
        with self._lock:
            self._thread = None


default_queue = SendQueue()
