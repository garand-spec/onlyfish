import json
import urllib.request


def main():
    req1 = urllib.request.Request("http://127.0.0.1:8000/api/room/create", data=b"{}")
    res1 = urllib.request.urlopen(req1).read().decode()
    print("CREATE:", res1)
    data1 = json.loads(res1)
    room_id = data1["room_id"]

    req2 = urllib.request.Request(
        "http://127.0.0.1:8000/api/room/join",
        data=json.dumps({"room_id": room_id}).encode(),
    )
    res2 = urllib.request.urlopen(req2).read().decode()
    print("JOIN:", res2)


if __name__ == "__main__":
    main()
