# check.py : 학부 LLM 서버 연결 테스트
from llm import ask

HINT = {
    "AuthenticationError": "API 키 확인 (.env 파일의 QWEN_API_KEY, 키 만료·정지 여부)",
    "APIConnectionError": "인터넷 연결 또는 서버 주소 확인",
    "NotFoundError": "모델 이름 확인 → python models.py로 목록 조회",
    "RateLimitError": "여러 명이 동시에 요청 중 → 잠시 후 다시 실행",
}

print("LLM 서버에 질문을 보내는 중...")
try:
    print(ask("안녕! 너는 누구야? 한 문장으로 답해줘."))
    print("→ 연결 성공! 준비 완료")
except Exception as e:
    name = type(e).__name__
    print("→ 연결 실패 :", name)
    print("  확인할 것 :", HINT.get(name, str(e)))
