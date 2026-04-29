import urllib.request


def main():
    url = "https://nrqdjawnvmpkxxnqyxes.supabase.co/rest/v1/"
    headers = {
        "apikey": "sb_publishable_Xe6QetMj6H2dZw2yAoEBpQ_gcbxLdGn",
        "Authorization": "Bearer sb_publishable_Xe6QetMj6H2dZw2yAoEBpQ_gcbxLdGn",
    }

    try:
        req = urllib.request.Request(url, headers=headers)
        res = urllib.request.urlopen(req).read().decode()
        print("Success:", res)
    except Exception as error:
        print("Error:", error)


if __name__ == "__main__":
    main()
