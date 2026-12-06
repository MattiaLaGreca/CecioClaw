"""Tests for Laya ReflexLayer (System 1 tool suggestion engine)."""

import pytest
from unittest.mock import MagicMock, AsyncMock, patch
from core.engine.reflex_layer import ReflexLayer


def test_reflex_layer_init_and_config() -> None:
    custom_cfg = {
        "enabled": True,
        "model": "convaiinnovations/laya",
        "subfolder": "multilingual",
        "threshold": 0.60,
    }
    layer = ReflexLayer(config=custom_cfg)
    assert layer.is_enabled() is True
    assert layer.model_id == "convaiinnovations/laya"
    assert layer.subfolder == "multilingual"
    assert layer.threshold == 0.60


def test_reflex_layer_disabled() -> None:
    layer = ReflexLayer(config={"enabled": False})
    assert layer.is_enabled() is False


def test_reflex_layer_build_state_single_turn() -> None:
    layer = ReflexLayer()
    state = layer.build_state("Ho speso 50 euro al supermercato")
    assert state == "request: Ho speso 50 euro al supermercato"


def test_reflex_layer_build_state_multi_turn_anchor() -> None:
    layer = ReflexLayer()
    context = [
        {"role": "user", "content": "[10:30] Ho fatto 50 euro di spesa e 30 di benzina. Registrale."},
        {"role": "assistant", "content": "Ho registrato la spesa da 50 euro. Vuoi procedere con la benzina?"},
    ]
    state = layer.build_state("Procedi pure", context_window=context)
    assert "context:" in state
    assert "user: Ho fatto 50 euro di spesa" in state
    assert "assistant: Ho registrato la spesa da 50 euro" in state
    assert "request: Procedi pure" in state
    assert "goal:" not in state


def test_reflex_layer_build_questions() -> None:
    layer = ReflexLayer()
    tools = {
        "finanza": "gestione spese personali",
        "web_search": "ricerca sul web",
        "custom_tool": "strumento per operazioni personalizzate",
    }
    questions = layer.build_questions(tools)
    assert "recommended_tool" in questions
    q = questions["recommended_tool"]
    assert q["type"] == "choice"
    assert "criteria" in q
    assert "finanza" in q["criteria"]
    assert "web_search" in q["criteria"]
    assert "custom_tool" in q["criteria"]
    assert "none" not in q["criteria"]


def test_reflex_layer_format_suggestion_text() -> None:
    layer = ReflexLayer()
    assert layer.format_suggestion_text([]) == ""
    formatted = layer.format_suggestion_text([("finanza", 0.92)])
    assert "[System Reflex: possibili tool suggeriti: `finanza` (92%)." in formatted
    assert "Non sei obbligato a chiamarli" in formatted

    multi = layer.format_suggestion_text([("finanza", 0.92), ("cerca_memoria", 0.05)])
    assert formatted != multi
    assert "[System Reflex: possibili tool suggeriti: `finanza` (92%), `cerca_memoria` (5%)." in multi

    very_low = layer.format_suggestion_text([("finanza", 0.00005)])
    assert "<0.01%" in very_low

    one_dec_sub_one = layer.format_suggestion_text([("finanza", 0.008)])
    assert "(0.8%)" in one_dec_sub_one

    two_dec_sub_one = layer.format_suggestion_text([("finanza", 0.0025)])
    assert "(0.25%)" in two_dec_sub_one

    zero_val = layer.format_suggestion_text([("finanza", 0.0)])
    assert "(0%)" in zero_val


@pytest.mark.asyncio
async def test_reflex_layer_suggest_tools_mock() -> None:
    layer = ReflexLayer(config={"enabled": True, "top_k": 2})
    layer._agent = MagicMock()
    layer._agent.predict.return_value = {
        "answers": {
            "recommended_tool": {
                "choice": "finanza",
                "confidence": 0.88,
                "probabilities": {"finanza": 0.88, "timer": 0.08},
            }
        }
    }

    tools = {"finanza": "gestione spese", "timer": "sveglia"}
    res, params = await layer.suggest_tools("Registra 10 euro", tools)
    assert len(res) == 2
    assert res[0] == ("finanza", 0.88)
    assert res[1] == ("timer", 0.08)
    assert params == {}


@pytest.mark.asyncio
async def test_reflex_layer_suggest_tools_low_probabilities_kept() -> None:
    """Verify that even very low probabilities (e.g. 0.01%) are kept and returned."""
    layer = ReflexLayer(config={"enabled": True, "top_k": 2})
    layer._agent = MagicMock()
    layer._agent.predict.return_value = {
        "answers": {
            "recommended_tool": {
                "choice": "finanza",
                "confidence": 0.03,
                "probabilities": {"finanza": 0.03, "timer": 0.0001},
            }
        }
    }

    tools = {"finanza": "gestione spese", "timer": "sveglia"}
    res, params = await layer.suggest_tools("Ciao come va?", tools)
    assert len(res) == 2
    assert res[0] == ("finanza", 0.03)
    assert res[1] == ("timer", 0.0001)


def test_reflex_layer_build_state_with_tool_context() -> None:
    """Verify that tool results are included in rich multi-turn context."""
    layer = ReflexLayer()
    context = [
        {"role": "user", "content": "cambia tipo alla transazione"},
        {"role": "tool", "name": "finanza", "content": "ID: 342 | Tipo: INCOME | Importo: 15 euro"},
        {"role": "assistant", "content": "Transazione visualizzata."},
    ]
    state = layer.build_state("sei sicuro?", context_window=context, agent_name="RiccBot")
    assert "agent: RiccBot" in state
    assert "tool (finanza): ID: 342 | Tipo: INCOME" in state
    assert "assistant: Transazione visualizzata." in state
    assert "request: sei sicuro?" in state


@pytest.mark.asyncio
async def test_executor_react_loop_reflex_lifecycle() -> None:
    """Verify that reflex suggestions are attached during turn and stripped in finally."""
    from core.engine.executor import EngineExecutor

    mock_engine = MagicMock()
    mock_engine.agent_config = {"max_iterations": 1}
    mock_engine.model_config = {}
    mock_engine.config.get_default.return_value = 1
    mock_engine.config.get_dict.return_value = {"finanza": {}}
    mock_engine.current_agent = "RiccBot"
    mock_engine.context_window = []
    mock_engine._append_session = AsyncMock()
    mock_engine._check_context_saturation = AsyncMock()

    mock_reflex = MagicMock()
    mock_reflex.is_enabled.return_value = True
    mock_reflex.suggest_tools = AsyncMock(return_value=([("finanza", 0.89)], {"action": ("add", 0.89)}))
    mock_reflex.format_suggestion_text.return_value = "[System Reflex: tool suggeriti: `finanza` (89%)]"
    mock_engine.reflex_layer = mock_reflex

    mock_dispatcher = MagicMock()
    mock_dispatcher.tools_registry = {}
    mock_tool_cfg = MagicMock()
    mock_tool_cfg.description = "Gestione spese"
    mock_dispatcher.get_tool_config.return_value = mock_tool_cfg

    executor = EngineExecutor(mock_engine)

    # Mock _run_react_iterations to observe the context_window during execution
    captured_context_during_turn = []

    async def fake_run_react_iterations(*args, **kwargs):
        captured_context_during_turn.extend([dict(m) for m in mock_engine.context_window])

    with patch.object(executor, "_run_react_iterations", side_effect=fake_run_react_iterations):
        await executor._react_loop("Ho speso 20 euro", mock_dispatcher, MagicMock())

    # 1. After Lotto 4 reflex decoupling, user prompt is clean and not modified by reflex
    assert len(captured_context_during_turn) == 1
    assert captured_context_during_turn[0]["content"] == "Ho speso 20 euro"
    mock_reflex.suggest_tools.assert_not_called()

    # 2. _append_session received the clean session message (NO reflex suggestion in persistent disk history)
    mock_engine._append_session.assert_called_once()
    appended_entry = mock_engine._append_session.call_args[0][0]
    assert "[System Reflex:" not in appended_entry["content"]
    assert "Ho speso 20 euro" in appended_entry["content"]

    # 3. In finally, the context_window user message was cleaned up
    assert len(mock_engine.context_window) == 1
    final_user_msg = mock_engine.context_window[0]["content"]
    assert "[Suggerimento riflessivo:" not in final_user_msg
    assert "Ho speso 20 euro" in final_user_msg
    assert "_has_reflex_suggestion" not in mock_engine.context_window[0]


def test_reflex_layer_sub_questions_injection() -> None:
    """Verify that build_questions() only injects sub-questions for available tools."""
    layer = ReflexLayer()
    # 1. finanza available -> finanza_action and finanza_type present, scrivi_file_mode absent
    q1 = layer.build_questions({"finanza": "gestione finanze"})
    assert "recommended_tool" in q1
    assert "finanza_action" in q1
    assert "finanza_type" in q1
    assert q1["finanza_action"]["type"] == "choice"
    assert "edit" in q1["finanza_action"]["criteria"]
    assert "expected" in q1["finanza_type"]["criteria"]
    assert "scrivi_file_mode" not in q1

    # 2. finanza absent -> finanza_action and finanza_type absent, scrivi_file_mode & esplora_cartella_recursive present
    q2 = layer.build_questions({"scrivi_file": "scrittura file", "esplora_cartella": "esplora cartelle"})
    assert "finanza_action" not in q2
    assert "finanza_type" not in q2
    assert "scrivi_file_mode" in q2
    assert "esplora_cartella_recursive" in q2
    assert "overwrite" in q2["scrivi_file_mode"]["criteria"]
    assert "true" in q2["esplora_cartella_recursive"]["criteria"]


@pytest.mark.asyncio
async def test_reflex_layer_suggest_tools_with_params() -> None:
    """Verify that top tool categorical parameters are extracted and formatted."""
    layer = ReflexLayer(config={"enabled": True, "top_k": 3})
    layer._agent = MagicMock()
    layer._agent.predict.return_value = {
        "answers": {
            "recommended_tool": {
                "choice": "finanza",
                "confidence": 0.976,
                "probabilities": {"finanza": 0.976, "scrivi_file": 0.012, "cerca_memoria": 0.008},
            },
            "finanza_action": {
                "choice": "edit",
                "confidence": 0.924,
            },
            "finanza_type": {
                "choice": "expected",
                "confidence": 0.881,
            },
        }
    }

    tools = {
        "finanza": "gestione finanze",
        "scrivi_file": "scrittura file",
        "cerca_memoria": "ricerca memoria",
    }
    suggestions, params = await layer.suggest_tools(
        "cambia tipo all'ultima transazione di geremia e metti expected",
        tools,
    )

    assert len(suggestions) == 3
    assert suggestions[0] == ("finanza", 0.976)
    assert suggestions[1] == ("scrivi_file", 0.012)
    assert suggestions[2] == ("cerca_memoria", 0.008)

    assert "action" in params
    assert params["action"] == ("edit", 0.924)
    assert "type" in params
    assert params["type"] == ("expected", 0.881)

    formatted = layer.format_suggestion_text(suggestions, params)
    assert "[System Reflex: possibili tool suggeriti: `finanza` (97.6%), `scrivi_file` (1.2%), `cerca_memoria` (0.8%)." in formatted
    assert "Parametri consigliati per finanza: action='edit' (92.4%), type='expected' (88.1%)." in formatted
    assert "Nota: indicazioni orientative basate sul contesto. Non sei obbligato a chiamarli se la richiesta non necessita di tool o se preferisci adattare i parametri." in formatted


@pytest.mark.asyncio
async def test_reflex_layer_suggest_tools_with_boolean_params() -> None:
    """Verify that boolean choice parameters (e.g. recursive=False/True) are correctly parsed."""
    layer = ReflexLayer(config={"enabled": True, "top_k": 2})
    layer._agent = MagicMock()
    layer._agent.predict.return_value = {
        "answers": {
            "recommended_tool": {
                "choice": "esplora_cartella",
                "confidence": 0.95,
                "probabilities": {"esplora_cartella": 0.95, "leggi_file": 0.05},
            },
            "esplora_cartella_recursive": {
                "choice": False,  # Python boolean instead of string
                "confidence": 0.89,
            },
        }
    }

    tools = {
        "esplora_cartella": "elencare cartelle",
        "leggi_file": "leggere file",
    }
    suggestions, params = await layer.suggest_tools("mostra i file in questa cartella", tools)

    assert len(suggestions) == 2
    assert suggestions[0][0] == "esplora_cartella"
    assert "recursive" in params
    assert params["recursive"] == ("false", 0.89)

    formatted = layer.format_suggestion_text(suggestions, params)
    assert "recursive='false' (89%)" in formatted


@pytest.mark.asyncio
async def test_real_laya_inference_poc() -> None:
    """Integration test validating real Laya multilingual model inference."""
    layer = ReflexLayer(config={"enabled": True, "threshold": 0.50})
    tools = {
        "finanza": "personal finances, expenses, budget, contabilità e uscite",
        "web_search": "searching Google or the internet, current events, web lookup, notizie",
        "promemoria": "setting a timer, alarm, reminder or countdown, sveglie e promemoria",
    }
    suggestions, params = await layer.suggest_tools("Registra una spesa di 25 euro per il pranzo", tools)
    assert len(suggestions) >= 1
    assert suggestions[0][0] == "finanza"
    assert suggestions[0][1] >= 0.50


@pytest.mark.asyncio
async def test_real_laya_parameter_prediction() -> None:
    """Integration test: verify real Laya predicts finanza with action='edit' and type='expected'."""
    layer = ReflexLayer(config={"enabled": True, "threshold": 0.50})
    tools = {
        "finanza": "gestione finanze e contabilità personale, registrare, modificare, cambiare tipo, eliminare o controllare transazioni, spese, entrate, compensi ripetizioni, saldo, balance, portafoglio e investimenti",
        "scrivi_file": "creare, scrivere, modificare o salvare file sul disco",
        "cerca_memoria": "cercare nella memoria a lungo termine o nello storico delle sessioni passate conversazioni",
    }
    input_text = "cambia tipo all'ultima transazione di geremia e metti expected"
    suggestions, params = await layer.suggest_tools(input_text, tools)

    assert len(suggestions) >= 1
    assert suggestions[0][0] == "finanza"
    assert "action" in params, f"Expected 'action' in params, got {params}"
    assert params["action"][0] == "edit", f"Expected action='edit', got {params['action']}"
    assert "type" in params, f"Expected 'type' in params, got {params}"
    assert params["type"][0] == "expected", f"Expected type='expected', got {params['type']}"

