# llm.py : 학부 LLM 서버(Qwen)와 대화하는 코드 (수정하지 않고 그대로 사용)
import base64
import mimetypes
import os

from dotenv import load_dotenv      # .env 파일에서 키 읽기
from openai import OpenAI           # LLM 서버와 대화하는 라이브러리

load_dotenv()                       # .env 파일의 내용 불러오기
API_KEY = os.getenv("QWEN_API_KEY")
if not API_KEY:
    raise SystemExit("API 키가 없습니다. .env 파일에 QWEN_API_KEY=발급받은키 를 넣어주세요.")

client = OpenAI(
    api_key=API_KEY,                           # API 키 (.env 파일)
    base_url="https://code.cu.ac.kr/llm/v1",   # 학부 LLM 서버 주소
)
MODEL = "Qwen/Qwen3.8-Flash-Next-FP8"   # 사용할 모델 이름 (목록 : python models.py)

# 생각 모드 끄기 (더 빠른 답변)
NO_THINK = {"chat_template_kwargs": {"enable_thinking": False}}


def get_answer(messages):            # 메시지 목록 → 답변
    response = client.chat.completions.create(
        model=MODEL, messages=messages, temperature=0.3, extra_body=NO_THINK)
    return response.choices[0].message.content


def ask(question):                   # 질문 한 개 → 답변
    return get_answer([{"role": "user", "content": question}])


def ask_role(role, question):        # 역할(system) + 질문 → 답변
    return get_answer([
        {"role": "system", "content": role},
        {"role": "user", "content": question},
    ])


def ask_image(question, image_path):  # 사진 + 질문 → 답변
    kind = mimetypes.guess_type(image_path)[0] or "image/jpeg"
    with open(image_path, "rb") as f:
        data = base64.b64encode(f.read()).decode()
    return get_answer([{"role": "user", "content": [
        {"type": "image_url", "image_url": {"url": f"data:{kind};base64,{data}"}},
        {"type": "text", "text": question},
    ]}])
