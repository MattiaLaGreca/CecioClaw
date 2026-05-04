"""Test per le eccezioni custom di CecioClaw."""

import pytest
from core.common.exceptions import (
    CecioException,
    ConfigError,
    EngineError,
    ToolExecutionError,
    MemoryError,
    SessionError,
    ValidationError,
    LMStudioError,
)


class TestCecioExceptions:
    """Verifica gerarchia e comportamento delle eccezioni."""

    def test_base_exception_inherits_standard(self):
        assert issubclass(CecioException, Exception)

    def test_all_exceptions_inherit_from_cecio(self):
        subclasses = [ConfigError, EngineError, ToolExecutionError, MemoryError, SessionError, ValidationError, LMStudioError]
        for exc_class in subclasses:
            assert issubclass(exc_class, CecioException), f"{exc_class.__name__} non eredita da CecioException"

    def test_all_exceptions_inherit_from_exception(self):
        subclasses = [ConfigError, EngineError, ToolExecutionError, MemoryError, SessionError, ValidationError, LMStudioError]
        for exc_class in subclasses:
            assert issubclass(exc_class, Exception), f"{exc_class.__name__} non eredita da Exception"

    def test_exception_catch_as_base(self):
        with pytest.raises(CecioException):
            raise ConfigError("test config error")

    def test_specific_exception_type_preserved(self):
        caught = None
        try:
            raise ToolExecutionError("tool failed")
        except ToolExecutionError as e:
            caught = e
        assert isinstance(caught, CecioException)  # eredita da base
        assert str(caught) == "tool failed"

    def test_exception_message_preserved(self):
        msg = "custom error message"
        exc = ValidationError(msg)
        assert str(exc) == msg

    @pytest.mark.parametrize("exc_class", [
        ConfigError, EngineError, ToolExecutionError, MemoryError, SessionError, ValidationError, LMStudioError
    ])
    def test_all_exceptions_instantiable(self, exc_class):
        """Verifica che tutte le eccezioni possano essere istanziate."""
        e = exc_class("test")
        assert isinstance(e, CecioException)

    def test_exception_with_args(self):
        exc = EngineError("error1", "error2")
        assert len(exc.args) == 2