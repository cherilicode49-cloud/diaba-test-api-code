from botocore.exceptions import ClientError
from storages.backends.s3boto3 import S3Boto3Storage


class CustomS3Boto3Storage(S3Boto3Storage):
    """
    Custom S3 storage backend that checks if the file name/path is an external
    direct URL (e.g. from Yiwugo: https://img.yiwugo.com/..., http://..., https://...).
    
    - If it is an external URL, returns the raw URL directly without prefixing S3 bucket domain.
    - If it is a normal uploaded file (e.g. image/product/image/...), delegates to standard S3Boto3Storage.url().
    """

    def exists(self, name):
        try:
            return super().exists(name)
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            if status in (403, 404) or code in ("403", "404", "Forbidden", "NoSuchKey"):
                return False
            raise

    def url(self, name, parameters=None, expire=None, http_method=None):
        if not name:
            return ""
        name_str = str(name).strip()
        if name_str.startswith("//"):
            name_str = "https:" + name_str
        elif name_str.startswith("https:/") and not name_str.startswith("https://"):
            name_str = "https://" + name_str[len("https:/"):].lstrip("/")
        elif name_str.startswith("http:/") and not name_str.startswith("http://"):
            name_str = "https://" + name_str[len("http:/"):].lstrip("/")
        elif name_str.startswith("http://"):
            name_str = "https://" + name_str[7:]

        if (
            name_str.startswith("https://")
            or "yiwugo.com" in name_str
            or "yiwugou.com" in name_str
        ):
            if not name_str.startswith("https://"):
                return "https://" + name_str.lstrip("/")
            return name_str
        result = super().url(name, parameters=parameters, expire=expire, http_method=http_method)
        if result and str(result).startswith("http://"):
            result = "https://" + str(result)[7:]
        return result

