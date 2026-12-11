import json
import os
from typing import Any

import httpx


VAST_API = "https://console.vast.ai/api/v0"


class VastAIError(RuntimeError):
    pass


class VastAIClient:
    """Small async client for renting and destroying one on-demand Vast instance."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        template_hash_id: str | None = None,
        image: str | None = None,
        gpu_query: dict[str, Any] | None = None,
        disk_gb: int | None = None,
        container_args: str | None = None,
        startup_timeout_secs: int | None = None,
        port: int = 7860,
    ):
        self.api_key = api_key if api_key is not None else os.getenv("VAST_API_KEY", "")
        self.template_hash_id = template_hash_id or os.getenv("VAST_TEMPLATE_HASH_ID", "")
        self.image = image or os.getenv("VAST_DOCKER_IMAGE", "")
        raw_query = os.getenv("VAST_GPU_QUERY", "")
        try:
            self.gpu_query = gpu_query if gpu_query is not None else (
                json.loads(raw_query) if raw_query else {
                    "num_gpus": {"gte": 1},
                    "rentable": {"eq": True},
                    "type": "ondemand",
                    "limit": 5,
                }
            )
        except json.JSONDecodeError as exc:
            raise VastAIError("VAST_GPU_QUERY must be valid JSON.") from exc
        self.disk_gb = disk_gb if disk_gb is not None else int(os.getenv("VAST_DISK_GB", "30"))
        self.container_args = (
            container_args if container_args is not None
            else os.getenv("VAST_CONTAINER_ARGS", "")
        )
        self.startup_timeout_secs = (
            startup_timeout_secs
            if startup_timeout_secs is not None
            else int(os.getenv("VAST_STARTUP_TIMEOUT_SECS", "900"))
        )
        self.port = port
        self.client: httpx.AsyncClient | None = None

    async def __aenter__(self):
        if not self.api_key:
            raise VastAIError("VAST_API_KEY is required for Vast.ai worker mode.")
        if not self.template_hash_id and not self.image:
            raise VastAIError(
                "Set VAST_TEMPLATE_HASH_ID or VAST_DOCKER_IMAGE before using Vast.ai."
            )
        self.client = httpx.AsyncClient(
            base_url=VAST_API,
            headers={"Authorization": f"Bearer {self.api_key}"},
            timeout=httpx.Timeout(30, connect=10),
        )
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        if self.client is not None:
            await self.client.aclose()

    def _client(self) -> httpx.AsyncClient:
        if self.client is None:
            raise VastAIError("Vast.ai client is not initialized.")
        return self.client

    async def _json_request(self, method: str, path: str, **kwargs) -> dict:
        response = await self._client().request(method, path, **kwargs)
        if response.is_error:
            raise VastAIError(
                f"Vast.ai {method} {path} failed with HTTP {response.status_code}: "
                f"{response.text[:500]}"
            )
        try:
            data = response.json()
        except ValueError as exc:
            raise VastAIError("Vast.ai returned an invalid JSON response.") from exc
        if not isinstance(data, dict):
            raise VastAIError("Vast.ai returned an unexpected response.")
        return data

    async def create_worker(self, label: str) -> tuple[str, str]:
        offers_response = await self._json_request(
            "POST",
            "/bundles/",
            json=self.gpu_query,
        )
        offers = offers_response.get("offers", [])
        if not isinstance(offers, list) or not offers:
            raise VastAIError("Vast.ai has no rentable offers matching the configured GPU query.")
        offer_id = offers[0].get("id")
        if offer_id is None:
            raise VastAIError("Vast.ai returned an offer without an ID.")

        payload: dict[str, Any] = {
            "label": label[:100],
            "disk": self.disk_gb,
            "runtype": "args",
            "target_state": "running",
            "env": {f"-p {self.port}:{self.port}": "1"},
        }
        if self.template_hash_id:
            payload["template_hash_id"] = self.template_hash_id
        else:
            payload["image"] = self.image
            payload["args_str"] = self.container_args

        created = await self._json_request(
            "PUT",
            f"/asks/{offer_id}/",
            json=payload,
        )
        instance_id = created.get("new_contract") or created.get("instance_id")
        if instance_id is None:
            raise VastAIError("Vast.ai accepted the offer but returned no instance ID.")
        return str(instance_id), await self._wait_until_ready(str(instance_id))

    async def _wait_until_ready(self, instance_id: str) -> str:
        import asyncio

        timeout = self.startup_timeout_secs
        deadline = asyncio.get_running_loop().time() + timeout
        while asyncio.get_running_loop().time() < deadline:
            result = await self._json_request(
                "GET",
                f"/instances/{instance_id}/",
            )
            instance = result.get("instance", result)
            if not isinstance(instance, dict):
                raise VastAIError("Vast.ai returned an invalid instance state.")
            state = str(
                instance.get("actual_status")
                or instance.get("status")
                or ""
            ).lower()
            if state == "running":
                base_url = self._gradio_base_url(instance)
                if base_url:
                    return base_url
            if state in {"dead", "exited", "failed", "error"}:
                raise VastAIError(f"Vast.ai worker entered a terminal state: {state}.")
            await asyncio.sleep(5)
        raise VastAIError(
            f"Vast.ai worker {instance_id} did not become ready within {timeout} seconds."
        )

    def _gradio_base_url(self, instance: dict) -> str | None:
        ports = instance.get("ports")
        if isinstance(ports, dict):
            mappings = ports.get(f"{self.port}/tcp")
            if isinstance(mappings, list) and mappings:
                host_port = mappings[0].get("HostPort") or mappings[0].get("host_port")
                host_ip = mappings[0].get("HostIp") or instance.get("public_ipaddr")
                if host_port and host_ip:
                    return f"http://{host_ip}:{host_port}"
        host = instance.get("public_ipaddr")
        port = instance.get("port")
        if host and port:
            return f"http://{host}:{port}"
        return None

    async def destroy_worker(self, instance_id: str) -> None:
        response = await self._client().delete(f"/instances/{instance_id}/")
        if response.status_code == 404:
            return
        if response.is_error:
            raise VastAIError(
                f"Could not destroy Vast.ai worker {instance_id}: "
                f"HTTP {response.status_code}: {response.text[:500]}"
            )
