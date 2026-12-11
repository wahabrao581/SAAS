import json
import re

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import ValidationError
from tortoise.exceptions import IntegrityError

from apps.auth.models import User
from apps.auth.permissions import IsSuperUser, permission_required
from .models import Provider, ProviderModel
from fapix.core.router import register_urlpatterns
from fapix.router import DefaultRouter

from . import views
from .schemas import GenerationModelConfiguration, VastAISettingsUpdate
from .secrets import encrypt_provider_secret


router = APIRouter(
    prefix="/providers",
    tags=["Providers"],
)


def _vast_settings(provider: Provider | None) -> dict:
    settings = provider.settings if provider and isinstance(provider.settings, dict) else {}
    return {
        "template_hash_id": settings.get("template_hash_id", ""),
        "docker_image": settings.get("docker_image", ""),
        "container_args": settings.get("container_args", ""),
        "gpu_query": settings.get("gpu_query") or {
            "gpu_name": {"gte": "RTX 4090"},
            "num_gpus": {"gte": 1},
            "rentable": {"eq": True},
            "type": "ondemand",
            "limit": 5,
        },
        "disk_gb": settings.get("disk_gb", 30),
        "startup_timeout_secs": settings.get("startup_timeout_secs", 900),
        "gradio_port": settings.get("gradio_port", 7860),
        "api_key_saved": bool(settings.get("vast_api_key_encrypted")),
        "configured": bool(
            settings.get("vast_api_key_encrypted")
            and (settings.get("template_hash_id") or settings.get("docker_image"))
        ),
    }


@router.get("/admin/vast-ai")
async def get_vast_ai_settings(
    _: User = Depends(permission_required(IsSuperUser())),
):
    provider = await Provider.get_or_none(name="vastai")
    return _vast_settings(provider)


@router.put("/admin/vast-ai")
async def update_vast_ai_settings(
    data: VastAISettingsUpdate,
    _: User = Depends(permission_required(IsSuperUser())),
):
    provider = await Provider.get_or_none(name="vastai")
    if provider is None:
        provider = await Provider.create(
            name="vastai",
            display_name="Vast.ai",
            provider_type="other",
            is_active=True,
            settings={},
        )

    settings = dict(provider.settings) if isinstance(provider.settings, dict) else {}
    updates = data.model_dump(exclude={"api_key", "clear_api_key"})
    settings.update(updates)
    if data.api_key:
        settings["vast_api_key_encrypted"] = encrypt_provider_secret(data.api_key)
    elif data.clear_api_key:
        settings.pop("vast_api_key_encrypted", None)
    provider.settings = settings
    await provider.save(update_fields=["settings", "updated_at"])
    return _vast_settings(provider)


async def import_model_configuration(
    file: UploadFile = File(...),
    _: User = Depends(permission_required(IsSuperUser())),
):
    if file.content_type not in ("application/json", "text/json", None):
        raise HTTPException(status_code=415, detail="Upload a JSON file.")
    raw = await file.read(1_048_577)
    if len(raw) > 1_048_576:
        raise HTTPException(status_code=413, detail="Model configuration exceeds 1 MiB.")
    try:
        parsed = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=422, detail="The uploaded file is not valid JSON.") from exc

    configurations = parsed if isinstance(parsed, list) else [parsed]
    if not configurations or len(configurations) > 100:
        raise HTTPException(status_code=422, detail="Upload between 1 and 100 model configurations.")

    saved = []
    for item in configurations:
        try:
            config = GenerationModelConfiguration.model_validate(item)
        except ValidationError as exc:
            raise HTTPException(
                status_code=422,
                detail="Invalid model configuration; check required fields and field types.",
            ) from exc

        payload = config.model_dump(mode="json", exclude_none=True)
        if payload.get("api_token"):
            raise HTTPException(
                status_code=422,
                detail="Do not include api_token in uploaded JSON. Set api_token_env on the server instead.",
            )
        payload["api_token"] = ""
        hosting_mode = str(payload.get("hosting_mode", "gradio")).lower()
        safe_model_key = re.sub(r"[^a-zA-Z0-9_-]+", "-", config.id).strip("-").lower()
        provider_name = str(
            payload.get("provider_key")
            or f"{hosting_mode.replace('.', '-')}-{safe_model_key}"
        )[:100]
        if not provider_name.replace("-", "").replace("_", "").isalnum():
            raise HTTPException(status_code=422, detail="provider_key must be alphanumeric.")

        provider = await Provider.get_or_none(name=provider_name)
        if provider is None:
            try:
                provider = await Provider.create(
                    name=provider_name,
                    display_name=provider_name.replace("_", " ").title(),
                    provider_type="video_generation",
                    base_url=payload.get("base_url"),
                    api_key_env=payload.get("api_token_env"),
                    is_active=True,
                )
            except IntegrityError:
                provider = await Provider.get(name=provider_name)
        provider_updates = []
        if payload.get("base_url") is not None:
            provider.base_url = payload["base_url"]
            provider_updates.append("base_url")
        if payload.get("api_token_env") is not None:
            provider.api_key_env = payload["api_token_env"]
            provider_updates.append("api_key_env")
        if provider_updates:
            await provider.save(update_fields=[*provider_updates, "updated_at"])

        conflicting_model = await ProviderModel.filter(name=config.id).exclude(
            provider_id=provider.id
        ).first()
        if conflicting_model is not None:
            raise HTTPException(
                status_code=409,
                detail=f"Model id {config.id!r} is already assigned to another provider.",
            )
        model = await ProviderModel.get_or_none(
            provider_id=provider.id,
            name=config.id,
        )
        if model is None:
            model = await ProviderModel.create(
                provider_id=provider.id,
                name=config.id,
                display_name=config.name,
                description=payload.get("description"),
                capabilities=payload,
                is_active=not config.is_builtin_placeholder,
            )
        else:
            model.display_name = config.name
            model.description = payload.get("description")
            model.capabilities = payload
            model.is_active = not config.is_builtin_placeholder
            await model.save(
                update_fields=[
                    "display_name",
                    "description",
                    "capabilities",
                    "is_active",
                    "updated_at",
                ],
            )
        saved.append({"id": str(model.id), "name": model.name, "display_name": model.display_name})

    return {"imported": len(saved), "models": saved}


router.add_api_route(
    "/models/import-config",
    import_model_configuration,
    methods=["POST"],
    name="import-model-configuration",
)

provider_models_router = DefaultRouter()
provider_models_router.register(
    "models",
    views.ProviderModelViewSet,
    basename="provider-model",
)

providers_router = DefaultRouter()
providers_router.register(
    "",
    views.ProviderViewSet,
    basename="provider",
)

# Register the static /models paths before /{name} provider detail paths.
urlpatterns = provider_models_router.generate_urlpatterns()
urlpatterns.extend(
    providers_router.generate_urlpatterns()
)

register_urlpatterns(
    router,
    urlpatterns,
)
