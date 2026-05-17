import requests

def is_gamma_online(gpu_url: str, timeout: int) -> bool:
    try:
        response = requests.get(gpu_url, timeout=timeout)
        return response.status_code == 200
    except Exception:
        return False
