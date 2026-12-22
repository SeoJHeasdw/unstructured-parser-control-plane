"""데이터 표준 규칙: 거버넌스팀과 모델링팀이 합의한 사전 항목의 뜻, 이름 규칙, 원천 매핑 상태, 신청·AI의 범위.
화면(표준 사전 › 표준 규칙)이 이 목록을 그대로 그린다. 사전 점검 코드와 원천 매핑 상태는 빠짐없이 어느 규칙엔가 붙는다.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

from app.standards import designs
from app.standards.dictionary import FORMATS, ISSUES, is_deleted

KEEPS = {
    "block": "신청에서 막음",
    "check": "점검에서 알림",
    "compute": "사전으로 계산",
    "person": "사람이 판단",
    "agree": "합의(도구가 검사하지 않음)",
}
GROUPS = ("사전 항목", "도메인", "이름 규칙", "원천 매핑 상태", "신청과 승인", "AI")
FORMAT_NAMES = {"I": "정수", "BIG": "큰 정수", "N": "소수가 있는 수", "C": "고정 길이 글자", "V": "가변 길이 글자",
                "DTM": "일시", "B": "바이너리"}


@dataclass(frozen=True)
class Rule:
    id: str
    group: str
    title: str
    meaning: str                    # 합의한 뜻
    keep: str                       # KEEPS
    how: str                        # 이 도구가 지키는 방법
    examples: tuple[str, ...] = ()
    issues: tuple[str, ...] = ()    # dictionary.ISSUES
    states: tuple[str, ...] = ()    # designs.STATES
    tests: tuple[str, ...] = ()


T = "test_standards.py::"
COLS = "test_standards_dictionary_columns.py::"
RULES_TEST = "test_standards_rules.py::"
MAP = "test_standards_mapping_list.py::"

RULES: tuple[Rule, ...] = (
    # ------------------------------------------------------------ 사전 항목
    Rule("word", "사전 항목", "단어",
         "업무에서 의미를 갖는 가장 작은 단위다. 한글명과 영문명, 영문 약어를 함께 관리한다.",
         "block", "단어명·영문·영문 약어가 다른 표준 단어와 같으면 신청과 승인에서 막는다(띄어쓰기·대소문자 무시). 약어는 영문 대문자로 시작하고 대문자·숫자만 쓴다.",
         ("설비 · Equipment · EQUIP", "자산 · Asset · AST"),
         ("missing_name", "missing_abbr", "abbr_format", "duplicate_name", "repeated", "shared_abbr"),
         tests=(T + "test_word_dictionary_reports_its_own_problems",
                "test_standards_designs.py::test_reserved_words_and_normalized_english_rechecked_at_approval",
                RULES_TEST + "test_every_dictionary_check_can_be_triggered_and_is_explained")),
    Rule("classifier", "사전 항목", "분류어",
         "용어 맨 끝에 붙어 값의 성격을 정하는 단어다(코드·명·번호·일자·일시·여부·금액·수량 등). 분류어 이름이 곧 도메인 그룹 이름이다.",
         "compute", "분류어 여부는 Y·N으로 적는다. 용어의 마지막 단어로 도메인 그룹을 찾아 도메인 선택지를 만든다.",
         ("설비 자산 번호 → 분류어 ‘번호’", "작업 승인 여부 → 분류어 ‘여부’"), ("invalid_classifier",),
         tests=("test_standards_catalog.py::test_compose_adding_missing_words_and_multiple_source_rows",
                "test_standards_catalog.py::test_pending_domains_accept_later_classifier_approval",
                RULES_TEST + "test_every_dictionary_check_can_be_triggered_and_is_explained")),
    Rule("synonym", "사전 항목", "동의어",
         "표준 단어와 뜻이 같은 비표준 표현이다. 문서에 이 표현이 나오면 해당 표준 단어로 바꾼다.",
         "block", "동의어가 다른 표준 단어 이름과 같으면 신청에서 막는다. 이름 변환은 동의어를 그 표준 단어로 바꾸고 바꿨다고 표시한다.",
         ("장비 → 표준 단어 ‘설비’", "넘버 → 표준 단어 ‘번호’"), ("alias_is_word",),
         tests=(COLS + "test_synonyms_stay_out_and_similar_words_must_be_linked_both_ways",
                T + "test_synonyms_and_forbidden_words_become_standard_words_and_say_so")),
    Rule("similar", "사전 항목", "유의어",
         "뜻이 가까운 두 표준 단어다. 두 단어를 모두 유지하고 서로 연결한다.",
         "person", "다른 표준 단어 이름만 적는다. 없는 단어이거나 한쪽 단어에만 적혀 있으면 점검에서 알린다. 'AI 유의어 후보'는 후보만 내고 사람이 쌍을 골라 양쪽에 함께 신청한다.",
         ("접수 ↔ 등록", "상차 ↔ 적재"), ("similar_unknown", "similar_one_way"),
         tests=(COLS + "test_synonyms_stay_out_and_similar_words_must_be_linked_both_ways",
                "test_standards_similar.py::test_similar_pairs_come_only_from_the_narrowed_pool")),
    Rule("forbidden", "사전 항목", "금칙어",
         "용어 이름에 쓰지 않기로 한 표현이다. 쓰였으면 표준 단어로 바꾼다.",
         "block", "금칙어가 다른 표준 단어 이름과 같으면 신청에서 막는다. 이름 변환은 금칙어를 표준 단어로 바꾸고 주의로 표시한다.",
         ("기기 → 표준 단어 ‘설비’",), ("alias_is_word",),
         tests=(T + "test_synonyms_and_forbidden_words_become_standard_words_and_say_so",)),
    Rule("term", "사전 항목", "용어",
         "단어를 조합해 만든 컬럼 단위 이름이다. 같은 이름이라도 뜻이나 원천이 다르면 따로 둔다.",
         "block", "용어 ID가 있으면 ID로, 없으면 이름과 원천 목록으로 같은 용어인지 본다. 같은 용어의 내용이 서로 다르면 막는다.",
         ("고장 코드(MNT.REPAIR.FAULT_CD) · 고장 코드(LAB.TEST_RUN.ERR_CD)",), ("duplicate_term",),
         tests=("test_standards_catalog.py::test_check_and_approval_keep_distinct_origins",
                RULES_TEST + "test_every_dictionary_check_can_be_triggered_and_is_explained")),
    Rule("term-sources", "사전 항목", "원천 매핑 현황(용어 열)",
         "그 용어를 쓰는 원천 컬럼 목록이다. 한 용어에 시스템.테이블.컬럼을 여럿 둘 수 있다.",
         "check", "원천 매핑 현황이 있으면 시스템·테이블·컬럼은 머리글이 정확히 맞거나 직접 고른 열만 함께 읽는다. 잘못된 경로는 신청 전에 셀 주소와 값, 이유를 보인다. "
         "시스템이 빠진 테이블.컬럼과, 테이블·컬럼 없이 시스템만 적힌 칸은 점검에서 알린다. 전각 점(．)은 점으로 읽는다.",
         ("MNT.EQUIPMENT.EQNO, MNT.WORK_REQUEST.EQNO",), ("invalid_source", "missing_system", "system_only"),
         tests=(COLS + "test_exported_dictionaries_read_back_without_taking_computed_columns_as_sources",
                COLS + "test_term_sources_come_only_from_cells_that_form_a_path",
                COLS + "test_blocked_source_names_the_value_and_its_column",
                RULES_TEST + "test_every_dictionary_check_can_be_triggered_and_is_explained")),
    Rule("computed", "사전 항목", "관련 시스템 · 용어 연결 현황",
         "각 단어를 사용하는 승인 용어 수와 해당 용어의 원천 시스템을 표시한다. 용어 사전에서는 해당 용어의 원천 시스템만 보인다.",
         "compute", "단어 쪽은 승인 용어 전체를 풀어야 해서 '동기화'를 눌렀을 때 센다. 사전이 바뀌면 다시 동기화하라고 알린다. 승인본만 센다.",
         ("설비 → LAB, MNT · 28개",),
         tests=(COLS + "test_sync_counts_terms_and_systems_per_word_and_reports_when_stale",)),
    Rule("deleted", "사전 항목", "DEL_YN(삭제)",
         "사전 항목과 원천 행은 지우지 않고 DEL_YN=Y로 남긴다. 관리자가 나중에 되살린다.",
         "block", "삭제도 신청·승인을 거친다. 삭제한 항목은 이름 변환·점검·AI 근거에서 빠지고, 화면은 '삭제 포함'에서 보인다. 복원은 관리자 키로 한다. Excel의 DEL_YN은 Y·N만 받는다.",
         ("DEL_YN = Y",), ("invalid_deleted",),
         tests=(COLS + "test_delete_marks_del_yn_and_only_the_admin_restores",
                "test_standards_catalog.py::test_excel_deleted_rows_are_kept_as_deleted_and_memos_cleaned",
                COLS + "test_adding_a_deleted_word_again_restores_it_through_approval")),
    # ------------------------------------------------------------ 도메인
    Rule("domain-group", "도메인", "도메인 그룹",
         "분류어와 같은 이름의 규격 묶음이다(코드·명·번호·일자·일시·수량·수·ID 등). 한 그룹에 규격을 여럿 둘 수 있다. 일자·일시·시간·시각은 따로 나눈다.",
         "compute", "용어의 마지막 단어(분류어)로 그룹을 찾는다. 그 그룹의 규격이 하나면 도메인을 채우고, 여럿이면 사람이 고른다. 도메인 신청 뒤 같은 이름의 단어를 분류어(Y)로 승인해도 기존 신청을 계속 검토할 수 있다.",
         ("명 → V10 · V50 · V100",), ("missing_domain",),
         tests=("test_standards_catalog.py::test_compose_adding_missing_words_and_multiple_source_rows",
                "test_standards_catalog.py::test_pending_domains_accept_later_classifier_approval",
                RULES_TEST + "test_every_dictionary_check_can_be_triggered_and_is_explained")),
    Rule("domain-format", "도메인", "표준 도메인 · 형식 · TYPE · LENGTH",
         "표준 도메인은 형식 글자와 길이를 붙인 값이다(V10, N(12,2)). 형식은 I·C·V·DTM·BIG·N·B 가운데 하나, TYPE은 물리 자료형, LENGTH는 크기다.",
         "check", "둘 중 한쪽만 적어도 나머지를 채운다. 형식 글자를 모르거나 서로 맞지 않으면 알린다. TYPE은 DBMS마다 이름이 달라(VARCHAR2·NUMBER 등) 같은 뜻이면 맞는 것으로 본다.",
         ("V10 → V · VARCHAR · 10", "N(12,2) → N · NUMERIC · 12,2"), ("unknown_format", "format_mismatch"),
         tests=(COLS + "test_domain_columns_fill_from_the_standard_domain_and_flag_disagreements",)),
    # ------------------------------------------------------------ 이름 규칙
    Rule("term-spacing", "이름 규칙", "추천 용어의 띄어쓰기",
         "AI 추천 용어와 비표준 용어는 승인 단어 사전의 의미 단위마다 한 칸씩 띄어 쓴다.",
         "compute", "한 단어로 등록된 사업장과 ID는 더 나누지 않는다. 숫자는 앞 단어에 붙이고 미등록 구간이나 분절이 모호한 곳은 입력 표현을 유지한다.",
         ("지점ID → 지점 ID", "사업 장 I D → 사업장 ID"),
         tests=("test_standards_register.py::test_recommendation_spacing_follows_registered_units_in_both_columns",)),
    Rule("abbr-join", "이름 규칙", "영문 약어는 단어 약어를 밑줄로 잇는다",
         "용어의 영문 약어는 구성 단어의 영문 약어를 순서대로 `_`로 이은 것이다. 숫자는 앞 단어 약어에 붙인다.",
         "compute", "이름 변환·원천 매핑 현황·용어 등록 신청 모두 단어 사전으로 계산한다. 모델에 맡기지 않는다.",
         ("설비+자산+번호 → EQUIP_AST_NO", "주소1 → ADDR1"),
         tests=(T + "test_fewest_words_win_and_numbers_attach_to_the_previous_abbreviation",)),
    Rule("split", "이름 규칙", "한글명을 단어로 나누는 순서",
         "사전에 없는 글자가 가장 적은 조합을 고른다. 동률이면 단어 수가 적은 조합, 그다음에는 비표준 표현이 적은 조합을 고른다.",
         "person", "그래도 같은 점수가 둘 이상이면 고르지 않고 모두 보여 사람이 고르게 한다.",
         ("설비자산번호 → 설비+자산+번호",),
         tests=(T + "test_two_equally_good_splits_go_to_a_person_with_both_options",)),
    Rule("unknown-word", "이름 규칙", "사전에 없는 말이 있으면 약어를 비운다",
         "단어 사전에 없는 말이 한 조각이라도 있으면 약어를 지어내지 않는다. 그 말을 단어로 먼저 신청한다.",
         "compute", "원천 매핑 현황에서는 약어를 비우고 ‘입력 필요’로 표시한다. 용어 등록 신청에서 AI가 제안한 약어는 담당자가 따로 검토한다.",
         ("설비 고유 번호 → 약어 비움(‘고유’ 없음)",),
         tests=(T + "test_unknown_words_leave_the_abbreviation_blank_and_name_the_gap",)),
    Rule("length", "이름 규칙", "영문 약어 길이 한도",
         "영문 약어는 기본 30자를 넘지 않는다(오래된 DBMS의 식별자 한도). 한도는 화면에서 바꾼다.",
         "check", "넘으면 주의로 표시한다.", ("30자",),
         tests=(T + "test_existing_abbreviation_and_length_limit_are_checked",)),
    # ------------------------------------------------------------ 원천 매핑 상태
    Rule("state-missing", "원천 매핑 상태", "입력 필요",
         "용어·영문 약어·원천 테이블 가운데 빈 칸이 있거나 약어 모양이 맞지 않는 행이다. 사전으로 이름을 다 풀지 못했다.",
         "person", "용어가 비었으면 '용어가 빈 행만'으로 골라 용어 등록 신청으로 넘긴다. 약어만 비었으면 빠진 단어를 단어 사전에 먼저 신청한다.",
         states=("missing",), tests=(RULES_TEST + "test_each_mapping_state_follows_its_rule",)),
    Rule("state-ready", "원천 매핑 상태", "사전으로 채움",
         "컬럼명·기존 한글명을 단어 사전으로 풀어 용어와 영문 약어를 채운 행이다. 사람이 아직 보지 않았다.",
         "compute", "‘용어 신청 검토’에서 확인하거나 ‘용어 등록 신청’으로 넘겨 AI 추천과 비교한다.",
         states=("ready",), tests=(RULES_TEST + "test_each_mapping_state_follows_its_rule",)),
    Rule("state-linked", "원천 매핑 상태", "이미 매핑됨",
         "이 원천이 승인된 용어의 원천 매핑 현황에 이미 들어 있다.",
         "compute", "새로 신청할 것이 없다. 신청 가능 수에 넣지 않는다.",
         states=("linked",), tests=(RULES_TEST + "test_each_mapping_state_follows_its_rule",)),
    Rule("state-reviewed", "원천 매핑 상태", "검토 완료",
         "사람이 칸을 고쳤거나 후보를 골라 확인한 행이다.", "person", "신청할 수 있다.",
         states=("reviewed",), tests=(RULES_TEST + "test_each_mapping_state_follows_its_rule",)),
    Rule("state-ai", "원천 매핑 상태", "AI 초안",
         "예전 화면에서 받은 AI 초안이 붙은 행이다. 원천 매핑 현황은 지금 모델을 부르지 않는다.",
         "person", "초안을 적용하거나 기존 값을 유지한다. 적용 전에는 신청하지 않는다.",
         states=("ai",), tests=(RULES_TEST + "test_each_mapping_state_follows_its_rule",)),
    Rule("state-pending", "원천 매핑 상태", "승인 대기 · 승인 완료 · 반려",
         "용어 신청을 올린 뒤의 처리 결과다. 승인 대기와 승인 완료 행은 잠긴다.",
         "block", "반려된 행은 원천 컬럼을 눌러 의견을 보고 고친 뒤 다시 신청한다.",
         states=("pending", "approved", "rejected"),
         tests=("test_standards_mapping_list.py::test_pending_rows_cannot_be_deleted_and_approved_rows_keep_their_state_after_restore",
                RULES_TEST + "test_each_mapping_state_follows_its_rule")),
    Rule("state-deleted", "원천 매핑 상태", "삭제",
         "DEL_YN=Y로 남긴 원천 행이다. 목록에서 빠지고 처리 상태 '삭제'로 거르면 보인다.",
         "block", "편집·신청하지 않는다. 관리자가 복원하면 이전 상태로 돌아간다.",
         states=("deleted",), tests=(MAP + "test_rows_are_deleted_with_del_yn_and_only_the_admin_restores",)),
    Rule("origin-key", "원천 매핑 상태", "원천을 알아보는 열쇠",
         "원천 행은 시스템·스키마·테이블·컬럼 네 칸으로 알아본다(띄어쓰기·대소문자 무시).",
         "compute", "행 추가에서 같은 원천은 더하지 않고, 삭제된 원천은 되살리지 않고 따로 센다. Excel로 삭제할 때도 같은 열쇠로 찾는다.",
         ("MNT · MNT_OWN · EQUIPMENT · EQNO",),
         tests=(MAP + "test_rows_are_added_by_origin_and_previewed_before_saving",
                MAP + "test_a_listed_sheet_marks_its_rows_deleted_and_counts_what_it_could_not_find")),
    # ------------------------------------------------------------ 신청과 승인
    Rule("approval", "신청과 승인", "사전은 승인한 것만 바뀐다",
         "누구나 한 건이나 Excel로 변경을 신청하고, 관리자 키를 가진 사람이 승인해야 사전에 반영된다.",
         "block", "관리자가 추가·수정 신청을 직접 고쳐 승인할 수 있다. 신청 원안과 승인 결과는 변경 이력에 남는다.",
         tests=("test_standards_workflow.py::test_only_admin_can_publish_and_partial_decisions_have_history",
                "test_standards_workflow.py::test_review_corrections_are_previewed_bound_and_audited")),
    Rule("cascade", "신청과 승인", "단어·도메인 변경은 연결된 용어에 함께 반영",
         "단어 약어나 도메인을 바꾸면 그것을 쓰는 승인 용어도 함께 바뀐다. 쓰이는 도메인을 지우려면 대체 규격을 정해야 한다.",
         "block", "승인 창에서 바뀔 용어를 먼저 보여 주고, 대체 규격 없이 쓰이는 도메인은 지우지 못한다.",
         tests=("test_standards_catalog.py::test_cascade_and_replacement_with_audit",)),
    Rule("handover", "신청과 승인", "용어 등록 신청으로 넘기기",
         "용어가 비었거나 AI 추천과 비교할 행을 최대 100행까지 넘긴다. 최종 검토창에서 신청해야 승인 관리에 들어간다.",
         "block", "고른 행이 100행을 넘으면 넘기지 않고, 검색 결과째 넘기면 앞 100행만 넘긴다. 승인 대기·승인 완료·삭제 행은 넘기지 않는다.",
         tests=("test_standards_register.py::test_handover_is_capped_at_one_hundred_rows",)),
    # ------------------------------------------------------------ AI
    Rule("ai-standard", "AI", "AI 추천 용어",
         "고른 업무 자료를 근거로 모델이 낸 용어 후보다. 서버가 인용이 원문에 실제로 있는지 확인한 것만 남는다.",
         "person", "업무 자료가 없어도 용어 사전·단어 조합은 따로 표시한다. 후보를 선택하면 신청 용어와 사전값을 저장한다. 일반 등록에서 영문명·약어가 비면 AI 보완을 요청해 확인할 수 있다.",
         tests=("test_standards_register.py::test_candidates_share_context_but_only_standard_names_require_quotes",
                "test_registration_stream.py::test_compact_without_documents_keeps_dictionary_separate",
                "test_registration_stream.py::test_only_the_picked_unknown_term_gets_an_explicit_english_draft")),
    Rule("ai-nonstandard", "AI", "비표준 용어",
         "승인 용어 사전에 없는 새 조합이나 미등록 단어가 들어간 업무 표현이다.",
         "person", "업무 대상과 값의 성격이 드러나는 후보를 우선한다. 이미 승인된 이름은 빼고, 적합한 후보가 없으면 비워 둔다.",
         ("배송 유형 코드", "작업 일정 구분 번호"),
         tests=("test_standards_register.py::test_candidates_share_context_but_only_standard_names_require_quotes",
                "test_standards_register.py::test_specific_business_names_precede_literal_options_without_forcing_suffixes")),
    Rule("ai-button", "AI", "모델은 버튼을 눌렀을 때만 부른다",
         "목록을 열거나 사전을 조회하는 것으로는 모델을 부르지 않는다. 원천 매핑 현황은 모델을 쓰지 않는다.",
         "block", "원문 인용과 추정을 구분하고, 등록·연결·승인은 사람이 누른다.",
         tests=("test_standards_ai.py::test_gateway_slot_used_on_explicit_action_only",)),
)
BY_ID = {rule.id: rule for rule in RULES}


def catalog(store):
    """화면이 그리는 규칙 목록과, 지금 승인된 사전에서 뽑은 목록(분류어·도메인 그룹)."""
    words = [w for w in (store.read("words") or {}).get("entries", []) if not is_deleted(w)]
    domains = [d for d in (store.read("domains") or {}).get("entries", []) if not is_deleted(d)]
    groups = {}
    for item in domains:
        groups.setdefault(item["name"], []).append(item.get("domain", ""))
    return {
        "groups": list(GROUPS), "keeps": KEEPS, "issues": ISSUES,
        "states": designs.STATES,
        "rules": [asdict(rule) for rule in RULES],
        "formats": [{"code": code, "name": FORMAT_NAMES[code], "type": default, "names": sorted(names)}
                    for code, (default, names) in FORMATS.items()],
        "classifiers": sorted({w["name"] for w in words if w.get("classifier") == "Y"}),
        "domain_groups": [{"name": name, "domains": sorted(values)} for name, values in sorted(groups.items())],
    }
