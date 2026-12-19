"""Parametry systemu z pliku config/settings.toml, walidowane przez pydantic."""
import os
import tomllib
from datetime import date
from typing import Literal

from pydantic import AwareDatetime, BaseModel, Field

from algotrading.core.config import PROJECT_ROOT
from pydantic import AwareDatetime, BaseModel, Field, model_validator

SETTINGS_PATH = PROJECT_ROOT / "config" / "settings.toml"


class BinanceConfig(BaseModel):
    base_url: str
    symbols: list[str] = Field(min_length=1)
    kline_interval: str
    backfill_start: AwareDatetime
    request_limit: int = Field(ge=1, le=1500)
    weight_limit_per_minute: int = Field(gt=0)
    weight_safety_ratio: float = Field(gt=0, le=1)
    funding_limit: int = Field(default=1000, ge=1, le=1000)
    oi_period: str = "5m"
    oi_limit: int = Field(default=500, ge=1, le=500)


class FredSeries(BaseModel):
    id: str
    name: str
    frequency: Literal["daily", "weekly", "monthly"]
    units: str
    publication_lag_days: int = Field(ge=0)
    max_staleness_days: int = Field(gt=0)


class FredConfig(BaseModel):
    base_url: str
    start: date
    lookback_days: int = Field(ge=0)
    series: list[FredSeries] = Field(min_length=1)

class RegimeConfig(BaseModel):
    trend_band: float = Field(default=0.02, ge=0)
    vol_low: float = Field(default=0.33, gt=0, lt=1)
    vol_high: float = Field(default=0.67, gt=0, lt=1)

class BacktestConfig(BaseModel):
    strategy: str = "ema_trend_regime"
    start: AwareDatetime
    end: AwareDatetime | None = None
    initial_capital: float = Field(default=10_000.0, gt=0)
    taker_fee: float = Field(default=0.0005, ge=0)
    slippage_bps: float = Field(default=2.0, ge=0)
    risk_per_trade: float = Field(default=0.01, gt=0, le=0.05)
    atr_stop_mult: float = Field(default=2.0, gt=0)
    atr_take_mult: float = Field(default=4.0, gt=0)
    max_leverage: float = Field(default=1.0, gt=0, le=1.0)
    regime_timeframe: Literal["4h", "1d"] = "1d"

class RiskConfig(BaseModel):
    risk_per_trade: float = Field(default=0.01, gt=0, le=0.02)
    max_total_leverage: float = Field(default=1.0, gt=0, le=1.0)
    max_open_positions: int = Field(default=3, ge=1)
    daily_loss_limit: float = Field(default=0.03, gt=0, lt=1)
    max_drawdown_halt: float = Field(default=0.10, gt=0, lt=1)
    max_data_age_minutes: float = Field(default=5.0, gt=0)
    min_notional: float = Field(default=10.0, ge=0)
    require_regime_alignment: bool = True


class AgentConfig(BaseModel):
    enabled: bool = False
    base_url: str = "http://localhost:11434"
    model: str = "qwen3:8b"
    timeout_seconds: float = Field(default=120.0, gt=0)
    max_retries: int = Field(default=1, ge=0, le=3)
    prompt_version: str = "decision_v1"
    think: bool = False


class PaperAccountConfig(BaseModel):
    account_id: str
    strategy: str = "ema_trend_regime"
    initial_capital: float = Field(default=10_000.0, gt=0)
    use_agent: bool = False

class PaperConfig(BaseModel):
    accounts: list[PaperAccountConfig] = Field(min_length=1)

    @model_validator(mode="after")
    def unique_ids(self) -> "PaperConfig":
        ids = [a.account_id for a in self.accounts]
        if len(ids) != len(set(ids)):
            raise ValueError(f"Zduplikowane account_id w [paper]: {ids}")
        return self

class AppConfig(BaseModel):
    binance: BinanceConfig
    fred: FredConfig
    regime: RegimeConfig = RegimeConfig()
    backtest: BacktestConfig
    risk: RiskConfig = RiskConfig()
    paper: PaperConfig
    agent: AgentConfig = AgentConfig()

def load_app_config() -> AppConfig:
    with SETTINGS_PATH.open("rb") as file:
        data = tomllib.load(file)
    config = AppConfig.model_validate(data)
    if url := os.environ.get("AGENT_BASE_URL"):
        config.agent.base_url = url
    if model := os.environ.get("AGENT_MODEL"):
        config.agent.model = model
    return config
