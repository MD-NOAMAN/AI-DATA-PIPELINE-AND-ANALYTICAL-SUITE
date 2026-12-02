import pandas as pd
import requests

class DataIngester:
    @staticmethod
    def load_csv(uploaded_file) -> tuple[pd.DataFrame, str]:
        try:
            df = pd.read_csv(uploaded_file)
            return df, None
        except Exception as e:
            return None, f"CSV Load Error: {str(e)}"

    @staticmethod
    def load_api(api_url: str) -> tuple[pd.DataFrame, str]:
        try:
            response = requests.get(api_url, timeout=10)
            if response.status_code != 200:
                return None, f"API Error: Status Code {response.status_code}"
            
            data = response.json()
            
            # Automatically flatten nested JSON responses (e.g., Open-Meteo, weather APIs)
            if isinstance(data, dict):
                # If it's a single dictionary with nested dicts, normalize it
                df = pd.json_normalize(data)
            elif isinstance(data, list):
                df = pd.json_normalize(data)
            else:
                return None, "Unsupported JSON response format."
                
            return df, None
        except Exception as e:
            return None, f"API Load Error: {str(e)}"