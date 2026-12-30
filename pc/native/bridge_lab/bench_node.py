"""Local WS wall-clock samples in private lab nodes; no real account or network."""
import asyncio
from pathlib import Path
import secrets
import statistics
import sys
import tempfile
import time

from check_node import EXE, HOST, A, B, Native, addr, appended, client, node, serve


async def bench(root):
    for name, count in ((A, 5500), (B, 25)):
        (root / name).mkdir()
        with (root / name / "snapshot.jsonl").open("wb") as file:
            for i in range(count):
                file.write(appended(i, 8192))
    print("bytes", (root / A / "snapshot.jsonl").stat().st_size)
    native = Native()
    binaries = [EXE]
    if len(sys.argv) == 3:
        binaries.append(Path(sys.argv[2]).resolve(strict=True))
    assert all(p.name == "StarlyBridgeLab.exe" for p in binaries)
    results = {p: {k: [] for k in ("first", "hot", "older", "other_peer_ping")} for p in binaries}
    # Alternate the two builds over a single synthetic long file, changing
    # which one goes first each round. Both processes exit before the next.
    order = [p for i in range(10 if len(binaries)>1 else 5)
             for p in (binaries if i % 2 == 0 else reversed(binaries))]
    async with serve(native.handle, HOST, 0) as server:
        cfg = dict(threads=[dict(id=A, title="long"), dict(id=B, title="short")],
                   proxyKey=native.key, proxyPort=addr(server), journalKey=secrets.token_hex(32))
        for executable in order:
            times = results[executable]
            async with node(root, cfg, executable=executable) as (_, info):
                async with client(info) as a, client(info, B) as b:
                    async def sample(tag, before=""):
                        start = time.perf_counter()
                        page = (await a.request("codex_thread_request", historyMode="text",
                                                limit=15, beforeMessageId=before))["thread"]
                        times[tag].append((time.perf_counter() - start) * 1000)
                        assert sum(row["role"] in ("user", "assistant") for row in page["messages"]) == 15
                        if not before:
                            assert page["messages"][-1]["id"] == "a5499"
                        return page["historyCursor"]

                    read = asyncio.create_task(sample("first"))
                    await asyncio.sleep(.005)
                    started = time.perf_counter()
                    assert (await b.request("ping"))["type"] == "pong"
                    times["other_peer_ping"].append((time.perf_counter()-started)*1000)
                    cursor = await read
                    for i in range(12):
                        await sample("hot")
                        cursor = await sample("older", cursor)
    assert not native.calls
    for p, times in results.items():
        print(p.parent.parent.name)
        for tag, rows in times.items():
            print(tag, len(rows), "median_ms", round(statistics.median(rows), 2),
                  "max_ms", round(max(rows), 2))


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="starly-node-") as directory:
        asyncio.run(bench(Path(directory)))
