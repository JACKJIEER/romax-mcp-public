"""Exercise a checkout over stdio. Default is offline. See README for optional real runs."""

import argparse
import asyncio
import json
import os
import sys
from datetime import timedelta
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

BASE = Path(__file__).resolve().parents[1]


async def run(mode):
    env = {k: v for k, v in os.environ.items() if k.startswith("ROMAX_")}
    env["PYTHONUTF8"] = "1"
    params = StdioServerParameters(
        command=sys.executable, args=[str(BASE / "run_server.py")], env=env
    )
    async with (
        stdio_client(params) as (rx, tx),
        ClientSession(rx, tx, read_timeout_seconds=timedelta(minutes=15)) as session,
    ):
        await session.initialize()
        print("Tools:", len((await session.list_tools()).tools))

        async def call(tool, **kwargs):
            reply = await session.call_tool("romax_" + tool, kwargs)
            if reply.isError:
                raise RuntimeError(reply.content[0].text)
            obj = reply.structuredContent or json.loads(reply.content[0].text)
            print(tool, json.dumps(obj, ensure_ascii=False, indent=2), flush=True)
            if obj.get("ok") is False:
                raise RuntimeError("Inspect the job files above")
            return obj

        await call("status")
        train = json.loads((BASE / "examples/single-stage.json").read_text("utf8"))
        if mode == "design":
            model = await call("design", train=train)
            await call("rexs", file=model["file"])
        elif mode == "assembly":
            await call("pipeline", train=train)
        elif mode == "loadcase":
            # Teaching pair. Look dimensions up locally to avoid distributing catalogues.
            for shaft, code in zip(train["shafts"], ["6204", "6206"], strict=True):
                candidates = (
                    await call("bearing", designation=code, manufacturer="Koyo")
                )["matches"]
                if len(candidates) != 1:
                    raise RuntimeError(
                        "This example requires a unique local catalogue match"
                    )
                b = candidates[0]
                shaft["sections"][0][1] = b["bore_mm"]
                shaft["supports"] = [
                    {
                        "x": x,
                        "width": b["width_mm"],
                        "bore_mm": b["bore_mm"],
                        "od_mm": b["od_mm"],
                        "manufacturer": b["manufacturer"],
                        "designation": code,
                        "axial": "both_directions" if x == 12 else "no_direction",
                    }
                    for x in (12, 98)
                ]
            train["ports"] = {"input_x": 0, "output_x": 110}
            await call("validate", train=train)
            run = await call(
                "loadcase",
                train=train,
                load={
                    "name": "Check",
                    "speed_rpm": 1000,
                    "torque_nm": 1,
                    "duration_h": 1,
                    "temperature_c": 70,
                },
                solve=True,
            )
            await call("results", file=run["summary"])
        elif mode == "study":
            ex = await call("prepare_example", with_power=True)
            await call("template", template=ex["template"])
            await call(
                "study",
                model=ex["model"],
                template=ex["template"],
                cases=[{"0": 1000}, {"0": 2000}],
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "mode",
        nargs="?",
        default="design",
        choices=["design", "assembly", "study", "loadcase"],
    )
    asyncio.run(run(parser.parse_args().mode))
