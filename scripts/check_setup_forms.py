"""Check every setup form with the serializer from the installed HA runtime."""

import asyncio
import json
import sys
from types import SimpleNamespace


async def check_forms():
    # Run inside the HA test container, without connecting to any controller.
    sys.path.insert(0, "/config")
    import probatio
    from homeassistant.helpers import config_validation as cv

    from custom_components.gavazzi_sh2web24.config_flow import GavazziConfigFlow
    from custom_components.gavazzi_sh2web24.mapping import Control

    flow = GavazziConfigFlow()
    flow.context = {}
    flow._controls = [Control("Test light", "test_light", 0)]
    for step in ("user", "upload", "sftp", "select"):
        result = await getattr(flow, f"async_step_{step}")()
        fields = probatio.to_field_list(
            result["data_schema"],
            custom_serializer=cv.custom_serializer,
        )
        json.dumps(fields)
        print(f"{step}: schema serialization OK")
    entry = SimpleNamespace(
        title="Sample controller",
        data={"username": "sample-user", "password": "synthetic-password"},
    )
    flow._get_reconfigure_entry = lambda: entry
    result = await flow.async_step_reconfigure()
    json.dumps(
        probatio.to_field_list(result["data_schema"], custom_serializer=cv.custom_serializer)
    )
    print("reconfigure: schema serialization OK")
    result = await flow.async_step_sftp()
    fields = probatio.to_field_list(result["data_schema"], custom_serializer=cv.custom_serializer)
    serialized = json.dumps(fields)
    assert "synthetic-password" not in serialized
    print("sftp with saved credentials: schema serialization OK; password omitted")


if __name__ == "__main__":
    asyncio.run(check_forms())
