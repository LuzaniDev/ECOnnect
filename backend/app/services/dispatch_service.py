import httpx


async def dispatch_http(url: str, *, payload, headers: dict | None = None, timeout: int = 30) -> dict:
    """POST unico usado por todos os motores de disparo (integrations,
    client billing). `payload` como dict/list vai como `json=`; como string
    (corpo ja serializado) vai como `data=`, respeitando o Content-Type
    definido em `headers`.
    """
    headers = dict(headers or {})
    async with httpx.AsyncClient(timeout=timeout) as client:
        if isinstance(payload, (dict, list)):
            response = await client.post(url, json=payload, headers=headers)
        else:
            response = await client.post(url, data=payload, headers=headers)
        response.raise_for_status()
        return response.json()
