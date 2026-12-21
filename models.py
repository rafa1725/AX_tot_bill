# models.py : 학부 LLM 서버에서 사용할 수 있는 모델 목록 조회
from llm import MODEL, client

print("학부 LLM 서버에서 사용할 수 있는 모델")
for m in client.models.list().data:       # 서버에 등록된 모델 목록 받기
    mark = "   ← 지금 사용 중 (llm.py의 MODEL)" if m.id == MODEL else ""
    print(" -", m.id + mark)
