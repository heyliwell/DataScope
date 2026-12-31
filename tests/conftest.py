"""Synthetic fixtures aligned with DataScope SRS v0.9."""

from base64 import b64encode
from io import BytesIO

from PIL import Image
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from datascope.import_service import ImportService
from datascope.parquet_store import ParquetStore
from datascope.repository import SqliteRepository


@pytest.fixture
def image_base64():
    stream = BytesIO()
    with Image.new("RGB", (64, 40), "#16a398") as image:
        image.save(stream, "PNG")
    return b64encode(stream.getvalue()).decode("ascii")


@pytest.fixture
def sample_table(image_base64):
    return pa.table({
        "image_base64": [image_base64, image_base64, "!bad!", image_base64, image_base64, None],
        "text": ["正常样本", " \t　", "无法解析的图片", "重复组·保留", "重复组·排除", None],
        "id": ["r1", "r2", "r3", "重复-ID", "重复-ID", "r6"],
    })


@pytest.fixture
def sample_file(tmp_path, sample_table):
    dest = tmp_path / "中文路径"
    dest.mkdir()
    path = dest / "六行样本.parquet"
    pq.write_table(sample_table, path, row_group_size=2)
    return path


@pytest.fixture
def services(tmp_path):
    root = tmp_path / "app"
    db = SqliteRepository(root)
    parquet = ParquetStore(root)
    return db, parquet, ImportService(parquet, db)
