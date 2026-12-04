# Deep Agents API 검증 (설치본 직접 확인)

검증 시각: 2026-12-04 KST
검증 방법: 작업 환경에 `deepagents==0.7.44`를 설치하고 파이썬으로 `inspect`를 돌려 시그니처와 클래스를 직접 확인했다. 문서나 블로그 문구를 근거로 삼지 않았다.

## 설치본

```
$ python3 -m pip install deepagents==0.7.44
$ python3 -c "import deepagents; print(deepagents.__version__)"
0.7.44
```

`tests/test_api.py`가 아래 항목을 매번 검사한다. 패키지 버전이 바뀌어 API가 사라지면 테스트가 먼저 깨진다.

## 확인한 것

| 항목 | 실제 확인 결과 |
|---|---|
| `create_deep_agent` 시그니처 | `(model, tools, *, system_prompt, subagents, skills, memory, permissions, backend, interrupt_on, response_format, state_schema, context_schema, checkpointer, store, debug, name, cache)` |
| `deepagents.FilesystemPermission` | 존재. `(operations: list["read"|"write"], paths: list[str], mode: "allow"|"deny"|"interrupt" = "allow")` |
| `permissions` 전달 | `create_deep_agent(..., permissions=[...])`로 전달. 선언 순서대로 평가하고 첫 일치가 이긴다. 일치하는 규칙이 없으면 허용이 기본값이다. |
| 권한이 적용되는 범위 | 패키지 문서 기준 내장 파일 도구(`ls`, `read_file`, `glob`, `grep`, `write_file`, `edit_file`, `delete`)에만 적용된다. 사용자 정의 도구와 MCP 도구, 샌드박스 실행에는 적용되지 않는다. **샌드박스를 쓰지 않는다는 전제로만 이 경계를 주장한다.** |
| `SubAgent` | `TypedDict`. 필드: `name`, `description`, `tools`, `model`, `middleware`, `interrupt_on`, `skills`, `permissions`, `system_prompt` 등. `permissions`를 주면 부모 규칙을 완전히 대체한다. |
| `interrupt_on` | 도구 이름을 키로 받는다. 설정하면 `HumanInTheLoopMiddleware`가 스택에 자동으로 들어가고, 도구 실행 전에 멈춘다. 승인, 수정, 거절, 응답 중 허용할 결정을 `allowed_decisions`로 제한할 수 있다. |
| 재개 | `langgraph.types.Command(resume={"decisions": [{"type": "approve"}]})`로 같은 `thread_id`에 이어서 보낸다. 중단과 재개에는 체크포인터가 필요하다. |
| 체크포인터 | `langgraph.checkpoint.memory.InMemorySaver` 사용. 프로세스가 끝나면 사라지므로 제출 기록은 파일로도 남긴다. |
| 백엔드 | `deepagents.backends.FilesystemBackend(root_dir=..., virtual_mode=True)`. 실제 속성은 `cwd`, `virtual_mode`, `max_file_size_bytes`다. |
| 패키지의 보안 모델 | README에 "trust the LLM"이라고 명시되어 있다. 그래서 이 프로젝트는 모델의 자기 절제를 경계로 삼지 않고, 도구 목록과 규칙, 결정론 계층, 실행 직전 해시 검사로 경계를 만든다. |

## 확인하지 않은 것 (설계서에 쓰지 않음)

- 샌드박스 실행 격리. 이 프로젝트에는 코드 실행 도구가 없고, 샌드박스 백엔드도 쓰지 않는다.
- 네트워크 차단. 모델 호출 외에 네트워크를 쓰는 도구는 없다. `--live` 재확인만 사용자가 명시적으로 켤 때 읽기 요청을 보낸다.
- 서브에이전트 권한이 부모의 사용자 정의 도구까지 막아 준다는 주장. 패키지 문서가 부정하므로 하지 않는다. 리더 서브에이전트에는 애초에 읽기 도구 하나만 준다.

## 근거 명령

```
python3 -c "import inspect, deepagents; print(inspect.signature(deepagents.create_deep_agent))"
python3 -c "from deepagents import FilesystemPermission; print(inspect.signature(FilesystemPermission))"
python3 -c "import deepagents.middleware.subagents as s, inspect; print(inspect.getsource(s.SubAgent)[:2000])"
python3 -m pytest tests/test_api.py -q
```
