async def fetch_all(client, urls):
    results = []
    with open("log.txt") as log:
        for url in urls:
            try:
                response = await client.get(url)
            except TimeoutError:
                continue
            results.append(response)
    while results:
        break
    return results
