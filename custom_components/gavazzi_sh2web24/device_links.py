"""Device-parent metadata across Home Assistant registry API versions."""


def parent_device_kwargs(device_info_type, domain: str, entry_id: str, hub_device_id: str) -> dict:
    """Use native device IDs when supported; never pass both parent formats."""
    fields = getattr(device_info_type, "__dataclass_fields__", {}) or getattr(
        device_info_type, "__annotations__", {}
    )
    if "via_device_id" in fields:
        if not hub_device_id:
            raise ValueError("The controller device must be registered before its modules")
        return {"via_device_id": hub_device_id}
    return {"via_device": (domain, entry_id)}
