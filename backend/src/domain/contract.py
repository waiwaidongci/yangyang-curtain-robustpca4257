"""Input contract for 剧场帘幕巡检异常定位."""
from pydantic import BaseModel, ConfigDict, Field


SLUG = 'yangyang-curtain-robustpca'
TITLE = '剧场帘幕巡检异常定位'
METHOD = '稳健主成分低秩稀疏分解'
TEAM = '穗穹剧院织物养护组，按幕段巡看四块大帘和两套备幕'
WORKFLOW = '巡检台对每段测透光、色差、弯垂、厚度和反光。整批环境波动会导致固定阈值大量报点，局部污渍会拉偏普通主成分，维修单缺少复测通道。'
DOWNSTREAM = '向清洁和缝补岗交付每段的稀疏偏差、最大偏差通道以及低秩基准。'
RESOURCE = 'curtain-inspection-segments'
SAMPLE_FILE = 'curtain-fabric-inspect-b4.csv'
MIN_ROWS = 35


PRIMARY_OUTPUT = 'sparse_peak'


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False, strict=True)
    id: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9._-]+$")
    transmit_pct: float = Field(ge=0, le=100)
    color_delta: float = Field(ge=0, le=35)
    drape_mm: float = Field(ge=0, le=200)
    thickness_mm: float = Field(ge=0.1, le=8)
    reflect_pct: float = Field(ge=0, le=100)


class Parameters(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)
    deviation_limit: float = Field(1.7, ge=0.55, le=4)


def normalize(rows):
    identifiers = {row["id"] for row in rows}
    if len(identifiers) != len(rows):
        raise ValueError("Observation IDs must be unique within a batch.")
    return rows
