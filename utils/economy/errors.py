"""utils/economy/errors.py - Custom exception hierarchy for Dabot's multi-community economy."""

from __future__ import annotations


class EconomyError(Exception):
    """Base exception for all economy-related operations."""

    def __init__(self, message: str = "Error en el sistema económico"):
        super().__init__(message)
        self.message = message


class GuildContextRequiredError(EconomyError):
    """Raised when an operation lacks a valid guild context."""

    def __init__(self, message: str = "Esta operación requiere ejecutarse dentro de un servidor de Discord."):
        super().__init__(message)


class EconomyDisabledError(EconomyError):
    """Raised when the economy module is disabled for the requested guild."""

    def __init__(self, message: str = "El sistema económico está desactivado en este servidor."):
        super().__init__(message)


class InsufficientFundsError(EconomyError):
    """Raised when an account lacks sufficient balance for an operation."""

    def __init__(self, required: int | str = 0, available: int = 0, currency: str = "langostitas"):
        if isinstance(required, str):
            super().__init__(required)
            self.required = 0
            self.available = available
            self.currency = currency
            self.message = required
            return
        self.required = int(required)
        self.available = int(available)
        self.currency = currency
        diff = max(0, self.required - self.available)
        msg = f"Fondos insuficientes. Necesitas {self.required:,} {currency} (tienes {self.available:,}, faltan {diff:,})."
        super().__init__(msg)
        self.message = msg


class InvalidAmountError(EconomyError):
    """Raised when an invalid amount is provided (negative, zero, or non-integer)."""

    def __init__(self, message: str = "La cantidad debe ser un número entero positivo mayor que cero."):
        super().__init__(message)


class SelfTransactionError(EconomyError):
    """Raised when an operation targets the caller itself where not permitted."""

    def __init__(self, message: str = "No puedes realizar esta operación contigo mismo."):
        super().__init__(message)


class CooldownActiveError(EconomyError):
    """Raised when an economy activity is still on cooldown."""

    def __init__(self, action: str, remaining_seconds: float):
        self.action = action
        self.remaining_seconds = max(0.0, float(remaining_seconds))
        mins = int(self.remaining_seconds // 60)
        secs = int(self.remaining_seconds % 60)
        time_str = f"{mins}m {secs}s" if mins > 0 else f"{secs}s"
        msg = f"Debes esperar {time_str} antes de volver a usar '{action}'."
        super().__init__(msg)


class UserJailedError(EconomyError):
    """Raised when a jailed user attempts to perform restricted actions."""

    def __init__(self, remaining_or_msg: float | str = 0.0, remaining_seconds: float | None = None):
        if isinstance(remaining_or_msg, str):
            self.remaining_seconds = max(0.0, float(remaining_seconds or 0.0))
            super().__init__(remaining_or_msg)
            return
        self.remaining_seconds = max(0.0, float(remaining_or_msg))
        mins = int(self.remaining_seconds // 60)
        secs = int(self.remaining_seconds % 60)
        time_str = f"{mins}m {secs}s" if mins > 0 else f"{secs}s"
        msg = f"Estás en prisión. Te quedan {time_str} de condena o puedes pagar una fianza con un abogado."
        super().__init__(msg)


class ItemNotFoundError(EconomyError):
    """Raised when an item is not found in shop or inventory."""

    def __init__(self, item_id: str):
        self.item_id = item_id
        super().__init__(f"El artículo '{item_id}' no existe en el catálogo o inventario.")


class InsufficientStockError(EconomyError):
    """Raised when an item is out of stock or daily purchase limit exceeded."""

    def __init__(self, message: str = "No hay suficiente stock disponible de este artículo."):
        super().__init__(message)


class GangNotFoundError(EconomyError):
    """Raised when a requested gang does not exist."""

    def __init__(self, gang_identifier: str | int):
        self.gang_identifier = gang_identifier
        super().__init__(f"La banda '{gang_identifier}' no existe o ha sido disuelta.")


class OrderNotFoundError(EconomyError):
    """Raised when a trading order does not exist or has already been fulfilled."""

    def __init__(self, order_id: int):
        self.order_id = order_id
        super().__init__(f"La orden #{order_id} no existe o ya ha sido procesada/cancelada.")


class PositionNotFoundError(EconomyError):
    """Raised when a futures or leveraged position is not found."""

    def __init__(self, position_id: int):
        self.position_id = position_id
        super().__init__(f"La posición apalancada #{position_id} no existe o ya fue cerrada.")


class IdempotencyConflictError(EconomyError):
    """Raised when a duplicate operation is detected in flight or already finalized."""

    def __init__(self, op_key: str):
        self.op_key = op_key
        super().__init__(f"Operación duplicada detectada ({op_key}). Por favor espera a que finalice la anterior.")


class LimitExceededError(EconomyError):
    """Raised when an operation exceeds configured maximum amounts or quotas."""

    def __init__(self, message: str = "Se ha superado el límite permitido para esta operación."):
        super().__init__(message)

