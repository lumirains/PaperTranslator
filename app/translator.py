"""翻译层：统一走 OpenAI 协议，一份代码通吃 Gemini 兼容端点 / DeepSeek / Ollama。

抽象出 LLMProvider 之后，加新服务只需要加一个预设，不需要改流程代码。
另外提供 MockProvider，用于完全离线地验证界面与存档链路。
"""

from __future__ import annotations

import dataclasses
import logging
import threading
import time
from typing import Callable, Protocol, runtime_checkable

from PySide6.QtCore import QObject, QThread, Signal

from .config import (
    LOCAL_PROVIDERS,
    PROVIDER_PRESETS,
    AppConfig,
    LLMConfig,
    build_system_prompt,
    is_loopback_url,
    resolve_api_key,
    resolve_proxy,
)

log = logging.getLogger(__name__)


class ProviderError(Exception):
    """带中文消息与「是否值得重试」标记的业务异常。"""

    def __init__(self, message: str, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


@runtime_checkable
class LLMProvider(Protocol):
    name: str

    def translate(
        self,
        text: str,
        cancel_event: threading.Event | None = None,
        on_chunk: Callable[[str], None] | None = None,
    ) -> str: ...


# ---------------------------------------------------------------- 文本清洗

_PREFIXES = ("译文：", "译文:", "翻译：", "翻译:", "中文译文：", "中文译文:")


def clean_translation(text: str) -> str:
    text = (text or "").strip()
    if not text:
        return ""

    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()

    for prefix in _PREFIXES:
        if text.startswith(prefix):
            text = text[len(prefix) :].lstrip()
            break
    return text.strip()


# ---------------------------------------------------------------- 实现


class MockProvider:
    """离线自检用：不联网，返回确定性的占位译文。"""

    name = "mock"

    def __init__(self, delay: float = 0.5) -> None:
        self._delay = delay

    def translate(
        self,
        text: str,
        cancel_event: threading.Event | None = None,
        on_chunk: Callable[[str], None] | None = None,
    ) -> str:
        preview = " ".join((text or "").split())[:40]
        full = (
            "【模拟译文】离线自检模式，未调用任何网络接口。\n\n"
            f"识别到的原文共 {len(text or '')} 个字符，开头为：{preview}…\n\n"
            "切换到真实服务只需在设置里选择 Gemini 或 DeepSeek 并填入密钥。"
        )
        steps = 3
        step_delay = self._delay / steps
        for idx in range(1, steps + 1):
            deadline = time.monotonic() + step_delay
            while time.monotonic() < deadline:
                if cancel_event is not None and cancel_event.is_set():
                    raise ProviderError("已取消", retryable=False)
                time.sleep(0.03)
            if on_chunk is not None and idx < steps:
                cut = max(1, len(full) * idx // steps)
                on_chunk(full[:cut])
        return full


# ---------------------------------------------------------------- 代理


class OpenAICompatProvider:
    """任何兼容 /chat/completions 的服务。"""

    def __init__(self, cfg: LLMConfig, proxy: str = "") -> None:
        self.name = cfg.provider
        self._cfg = cfg

        resolved = cfg.resolved()
        self._base_url = resolved.base_url.strip()
        self._model = resolved.model.strip()
        self._temperature = float(resolved.temperature)
        self._timeout = float(resolved.timeout)
        self._max_retries = max(0, int(resolved.max_retries))
        self._stream = bool(resolved.stream)

        # Clash 之类的系统代理会把 127.0.0.1 也劫走，本地模型会报连接失败
        self._proxy = proxy
        self._http_client = None
        if is_loopback_url(self._base_url) and proxy:
            self._proxy = ""
            log.info("本地服务不使用代理：%s", self._base_url)

        if not self._base_url:
            raise ProviderError("尚未填写接口地址，请到设置里选择服务或填写 base_url", False)
        if not self._model:
            raise ProviderError("尚未填写模型名，请到设置里补全", False)

        key, source = resolve_api_key(resolved)
        if not key and resolved.provider in LOCAL_PROVIDERS:
            # 本地服务不校验 Key，但 OpenAI SDK 不允许空串
            key = "local"
            source = "local"
        if not key:
            env_name = PROVIDER_PRESETS.get(resolved.provider, {}).get("env_key", "")
            hint = f"（也可设置环境变量 {env_name}）" if env_name else ""
            raise ProviderError(f"尚未配置 API Key{hint}", False)
        log.info("翻译服务：%s，模型：%s，Key 来源：%s", self._base_url, self._model, source)

        self._client = self._build_client(key)

    def _build_client(self, key: str):
        """用 SDK 自带的 DefaultHttpxClient 显式指定代理，不再读写全局环境变量。

        openai 3.x 内部用 httpx2，外部不能直接 import httpx；DefaultHttpxClient 是官方入口。
        trust_env=False：忽略系统/环境代理，代理只由配置解析结果（self._proxy）决定。
        """
        from openai import DefaultHttpxClient, OpenAI

        if self._proxy:
            self._http_client = DefaultHttpxClient(proxy=self._proxy, trust_env=False)
            log.info("翻译请求走代理：%s", self._proxy)
        else:
            self._http_client = DefaultHttpxClient(trust_env=False)

        return OpenAI(
            api_key=key,
            base_url=self._base_url,
            timeout=self._timeout,
            max_retries=0,  # 重试由本类控制，便于插入取消检查
            http_client=self._http_client,
        )

    # ---------------------------------------------------------- 调用
    def translate(
        self,
        text: str,
        cancel_event: threading.Event | None = None,
        on_chunk: Callable[[str], None] | None = None,
    ) -> str:
        messages = [
            {"role": "system", "content": self._cfg.system_prompt},
            {"role": "user", "content": text},
        ]

        last_error: Exception | None = None
        for attempt in range(self._max_retries + 1):
            if cancel_event is not None and cancel_event.is_set():
                raise ProviderError("已取消", False)
            try:
                return self._request(messages, cancel_event, on_chunk)
            except Exception as exc:
                last_error = exc
                retryable = _is_retryable(exc)
                if not retryable or attempt >= self._max_retries:
                    raise
                delay = 2 * (attempt + 1)
                log.warning("翻译请求失败，%ss 后重试（%d/%d）：%s", delay, attempt + 1, self._max_retries, exc)
                if cancel_event is not None:
                    if cancel_event.wait(delay):
                        raise ProviderError("已取消", False)
                else:
                    time.sleep(delay)

        raise last_error or ProviderError("翻译失败", True)

    def _request(
        self,
        messages: list[dict],
        cancel_event: threading.Event | None,
        on_chunk: Callable[[str], None] | None = None,
    ) -> str:
        if self._stream:
            try:
                return self._request_stream(messages, cancel_event, on_chunk)
            except Exception as exc:
                # 极少数自定义端点不支持 stream=True：若尚未收到内容，退回非流式重试一次
                try:
                    import openai

                    is_bad_req = isinstance(exc, openai.BadRequestError)
                except Exception:
                    is_bad_req = False
                if not is_bad_req:
                    raise
                log.warning("服务端拒绝流式请求，退回普通模式：%s", exc)

        response = self._client.chat.completions.create(
            model=self._model,
            messages=messages,
            temperature=self._temperature,
        )
        if not response.choices:
            raise ProviderError("服务返回了空结果，请稍后重试", True)
        content = response.choices[0].message.content or ""
        result = clean_translation(content)
        if not result:
            raise ProviderError("服务返回了空译文，请稍后重试", True)
        return result

    def _request_stream(
        self,
        messages: list[dict],
        cancel_event: threading.Event | None,
        on_chunk: Callable[[str], None] | None,
    ) -> str:
        parts: list[str] = []
        last_emit = 0.0
        stream = self._client.chat.completions.create(
            model=self._model,
            messages=messages,
            temperature=self._temperature,
            stream=True,
        )
        try:
            for chunk in stream:
                if cancel_event is not None and cancel_event.is_set():
                    raise ProviderError("已取消", False)
                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta
                piece = getattr(delta, "content", None)
                if not piece:
                    continue
                parts.append(piece)
                if on_chunk is not None:
                    now = time.monotonic()
                    if now - last_emit >= 0.08:
                        partial = clean_translation("".join(parts))
                        if partial:
                            on_chunk(partial)
                            last_emit = now
        finally:
            try:
                stream.close()  # type: ignore[attr-defined]
            except Exception:
                pass
        result = clean_translation("".join(parts))
        if not result:
            raise ProviderError("服务返回了空译文，请稍后重试", True)
        return result

    def close(self) -> None:
        for closable in (self._client, self._http_client):
            try:
                if closable is not None:
                    closable.close()
            except Exception:
                pass


# ---------------------------------------------------------------- 错误映射


def _is_retryable(exc: Exception) -> bool:
    try:
        import openai
    except Exception:
        return False
    return isinstance(
        exc,
        (
            openai.RateLimitError,
            openai.APITimeoutError,
            openai.APIConnectionError,
            openai.InternalServerError,
        ),
    )


def describe_error(exc: Exception) -> tuple[str, bool]:
    """把 SDK 异常翻译成给用户看的中文。返回 (消息, 是否可重试)。"""
    try:
        import openai
    except Exception:
        return f"翻译失败：{exc}", True

    if isinstance(exc, openai.AuthenticationError):
        return "API Key 无效或已过期，请到设置里检查", False
    if isinstance(exc, openai.PermissionDeniedError):
        return "该 Key 没有访问此模型的权限，请检查模型名或账户状态", False
    if isinstance(exc, openai.RateLimitError):
        return "请求过于频繁或额度已用尽，请稍后重试", True
    if isinstance(exc, openai.NotFoundError):
        return "模型不存在或接口地址有误，请检查 model 与 base_url", False
    if isinstance(exc, openai.BadRequestError):
        return f"请求被拒绝：{getattr(exc, 'message', exc)}", False
    if isinstance(exc, openai.APITimeoutError):
        return "请求超时，可能是网络较慢或代理不稳定", True
    if isinstance(exc, openai.APIConnectionError):
        return "无法连接翻译服务，请检查网络与代理设置", True
    if isinstance(exc, openai.InternalServerError):
        return "翻译服务端错误，请稍后重试", True
    return f"翻译失败：{exc}", True


def with_abstract(cfg: AppConfig, abstract: str) -> AppConfig:
    """把 abstract 注入 system prompt，不改调用方持有的配置。"""
    llm = dataclasses.replace(
        cfg.llm, system_prompt=build_system_prompt(abstract, template=cfg.llm.system_prompt)
    )
    return dataclasses.replace(cfg, llm=llm)


def build_provider(cfg: AppConfig) -> LLMProvider:
    llm = cfg.llm.resolved()
    if llm.provider == "mock":
        return MockProvider()
    return OpenAICompatProvider(cfg.llm, proxy=resolve_proxy(cfg))


# ---------------------------------------------------------------- 后台任务


class _TranslateWorker(QThread):
    chunk = Signal(int, str)
    done = Signal(int, str)
    error = Signal(int, str, bool)

    def __init__(self, request_id: int, provider: LLMProvider, text: str) -> None:
        super().__init__()
        self._request_id = request_id
        self._provider = provider
        self._text = text
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def _on_chunk(self, partial: str) -> None:
        if not self._cancel.is_set():
            self.chunk.emit(self._request_id, partial)

    def run(self) -> None:
        try:
            result = self._provider.translate(self._text, self._cancel, on_chunk=self._on_chunk)
            if not self._cancel.is_set():
                self.done.emit(self._request_id, result)
        except ProviderError as exc:
            if not self._cancel.is_set():
                self.error.emit(self._request_id, str(exc), exc.retryable)
        except Exception as exc:
            log.exception("翻译线程异常")
            if not self._cancel.is_set():
                message, retryable = describe_error(exc)
                self.error.emit(self._request_id, message, retryable)
        finally:
            close = getattr(self._provider, "close", None)
            if callable(close):
                close()


class TranslationService(QObject):
    progress = Signal(int, str)  # request_id, 当前累计译文（流式增量）
    finished = Signal(int, str)
    failed = Signal(int, str, bool)  # request_id, 消息, 是否可重试

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._worker: _TranslateWorker | None = None
        self._retired: list[_TranslateWorker] = []
        self._next_id = 0

    def translate(self, text: str, cfg: AppConfig, abstract: str = "") -> int:
        self.cancel()
        request_id = self._next_id
        self._next_id += 1

        try:
            provider = build_provider(with_abstract(cfg, abstract))
        except ProviderError as exc:
            # 用 0 延迟的信号回传，调用方统一处理
            self.failed.emit(request_id, str(exc), exc.retryable)
            return request_id
        except Exception as exc:
            message, retryable = describe_error(exc)
            self.failed.emit(request_id, message, retryable)
            return request_id

        worker = _TranslateWorker(request_id, provider, text)
        worker.chunk.connect(self._on_chunk)
        worker.done.connect(self._on_done)
        worker.error.connect(self._on_error)
        worker.finished.connect(self._on_finished)
        self._worker = worker
        worker.start()
        return request_id

    def cancel(self) -> None:
        worker = self._worker
        self._worker = None
        if worker is not None and worker.isRunning():
            worker.cancel()
            self._retired.append(worker)  # 留着引用，等线程自己结束

    def _on_chunk(self, request_id: int, text: str) -> None:
        self.progress.emit(request_id, text)

    def _on_done(self, request_id: int, text: str) -> None:
        self.finished.emit(request_id, text)

    def _on_error(self, request_id: int, message: str, retryable: bool) -> None:
        self.failed.emit(request_id, message, retryable)

    def _on_finished(self) -> None:
        sender = self.sender()
        if sender is self._worker:
            self._worker = None
        elif sender in self._retired:
            self._retired.remove(sender)  # type: ignore[arg-type]

    def shutdown(self) -> None:
        worker = self._worker
        self.cancel()
        pending = list(self._retired)
        if worker is not None and worker not in pending:
            pending.append(worker)
        for item in pending:
            if item.isRunning() and not item.wait(1500):
                log.warning("翻译线程未在超时内退出")
