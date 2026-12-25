"""AS2 recording access over WebRTC. Single consumer, no shell or arbitrary paths."""
import json
from pathlib import Path

if __package__:
    from scripts.data import as2_storage_remote as agent, storage_wire as wire
else:
    import as2_storage_remote as agent
    import storage_wire as wire


class StorageService(wire.Service):
    def __init__(self, root, cipher):
        super().__init__(root, cipher, wire.COMMAND, wire.REPLY)

    def reset(self):
        self.metadata = b""
        self.selection = None

    def read(self, query):
        op = query["op"]
        key = query.get("key", "")
        offset = query.get("offset", 0)
        limit = wire.BLOCK * wire.WINDOW
        agent.require(type(offset) is int and 0 <= offset < 2**63, "Bad offset")
        if op == "fetch":
            name = query["name"]
            folder = agent.recording(self.root, key)
            files = agent.snapshot(folder)
            agent.require(self.selection == (key, files) and name in files, "Changed file")
            size = files[name][1]
            agent.require(offset <= size, "Invalid offset")
            with (folder / name).open("rb") as stream:
                stream.seek(offset)
                return size, stream.read(limit)
        if op != "more":
            agent.require(offset == 0, "Invalid offset")
            if op == "manifest":
                folder = agent.recording(self.root, key)
                files = agent.snapshot(folder)
                hashes = agent.worker(self.root, op, key)
                agent.require(files == agent.snapshot(folder), "Changed recording")
                self.selection = key, files
                result = hashes
            elif op in ("overview", "bytes"):
                result = agent.worker(self.root, op, key)
            elif op == "delete_selected" and query.get("confirm") == "permanently-delete-onboard":
                result = agent.worker(self.root, op, key, expected=query["expected"])
            else:
                raise ValueError("Unsupported operation")
            self.metadata = json.dumps(result, ensure_ascii=False, allow_nan=False).encode()
        return len(self.metadata), self.metadata[offset:offset+limit]


def main():
    root = Path.home() / "as2_platform"
    service = StorageService(root, wire.load_key(root / "config/storage.key"))
    wire.spin(service, "as2_storage")


if __name__ == "__main__":
    main()
