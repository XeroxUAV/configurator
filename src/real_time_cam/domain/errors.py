"""Domain-specific exceptions for camera configuration and flight-controller params."""


class DomainError(Exception):
    """Base exception for all pure domain validation and invariant failures."""


class InvalidStreamConfigError(DomainError):
    """Raised when resolution, frame rate, or bitrate violates camera limits."""


class InvalidEndpointError(DomainError):
    """Raised when a network host, port, or stream path is invalid."""


class UnknownEncoderError(DomainError):
    """Raised when an unregistered H.264 encoder kind is requested."""


class UnknownParamError(DomainError):
    """Raised when a parameter ID is outside the allow-listed catalog."""


class InvalidParamValueError(DomainError):
    """Raised when a requested parameter value violates range or enum bounds."""


class ParamWriteBlockedError(DomainError):
    """Raised when a safety gate blocks writing (read-only, armed, props on)."""


class ParamWriteConflictError(DomainError):
    """Raised when another parameter write is already in flight."""


class ParamWriteTimeoutError(DomainError):
    """Raised when the autopilot does not confirm PARAM_SET or COMMAND_LONG."""


class VehicleCommandRejectedError(DomainError):
    """Raised when the autopilot returns a non-accepted COMMAND_ACK result."""
