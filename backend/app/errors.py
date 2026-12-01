class BusinessError(Exception):
    """Erro de regra de negócio. É determinístico, então a resposta é guardada
    junto com a chave de idempotência (a retentativa recebe o mesmo erro)."""

    def __init__(self, status_code: int, code: str, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message

    def body(self) -> dict:
        return {"error": self.code, "message": self.message}
