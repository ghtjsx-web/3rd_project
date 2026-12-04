import { TableData } from "./types";

/**
 * 표 셀(행 라벨, 열 이름) 옆에 붙일 단위를 고르는 단일 함수입니다.
 *
 * 저장된 단위에는 알려진 오류가 두 가지 있어 화면에서 보정합니다(데이터는 그대로).
 * 1. 후처리(`pipeline/table_parse.py`)가 행 안에 '%' 칸이 하나라도 있으면 그 행 전체를
 *    unit_by_row "%"로 적습니다. 변화율·YoY 열 때문에 매출액 행까지 "%"가 됩니다.
 * 2. AI가 표 단위에 "십억원, %, %p"처럼 여러 단위를 한 문자열로 넣는 경우가 있습니다.
 *
 * 순서:
 * - 변화율 계열 열: unit_by_column → 행 단위가 "%"면 "%" → 없음
 * - 그 밖의 열:
 *   1. 행 이름 끝 괄호 단위 (예: "매출액 (십억원)" → 십억원)
 *   2. unit_by_row — 단, "%"는 행 이름이 비율 이름(률·율·비중 등)일 때만 믿음
 *   3. unit_by_column
 *   4. 표 단위
 * - 여러 단위가 섞인 값(쉼표 등)은 셀 옆에 붙이지 않습니다(표 위 "단위:" 줄에만 보임).
 */

const RATE_COLUMN_PATTERN = /(변화율|변동률|변동율|증감률|증감율|증감|증가율|성장률|변화|차이|yoy|qoq|mom|%)/i;
const RATE_LABEL_PATTERN = /(률|율|비중|비율|%|퍼센트|마진|margin|yield|roe|roa|roic)/i;
const LABEL_UNIT_PATTERN = /[(（\[]\s*([^()（）\[\]]{1,10}?)\s*[)）\]]\s*$/;
const MULTI_UNIT_PATTERN = /[,，、;\/]/;

function isRateLabel(label: string): boolean {
  // "환율"은 비율이 아님(원/달러 등)
  return RATE_LABEL_PATTERN.test(label.replace(/환율/g, ""));
}

function cleanUnit(value: unknown): string {
  if (typeof value !== "string") return "";
  const unit = value.trim();
  if (!unit || MULTI_UNIT_PATTERN.test(unit)) return "";
  return unit;
}

function unitFromLabel(rowLabel: string): string {
  const match = rowLabel.match(LABEL_UNIT_PATTERN);
  if (!match) return "";
  const unit = cleanUnit(match[1]);
  // "(E)", "(2025)", "(연결)" 같은 괄호는 단위가 아니므로 건너뜀
  if (!unit || /^\d/.test(unit) || /^[A-Za-z]$/.test(unit) || /연결|별도|누적|추정|잠정|실적/.test(unit)) {
    return "";
  }
  return unit;
}

export function unitFor(
  tableData?: TableData | null,
  rowLabel?: string | null,
  column?: string | null
): string {
  if (!tableData) return "";

  const label = (rowLabel ?? "").trim();
  const rowUnit = label ? cleanUnit(tableData.unit_by_row?.[label]) : "";
  const columnUnit = column ? cleanUnit(tableData.unit_by_column?.[column]) : "";
  const tableUnit = cleanUnit(tableData.unit);

  if (column && RATE_COLUMN_PATTERN.test(column)) {
    if (columnUnit) return columnUnit;
    if (rowUnit === "%") return "%";
    return "";
  }

  const labelUnit = label ? unitFromLabel(label) : "";
  if (labelUnit) return labelUnit;

  if (rowUnit && (rowUnit !== "%" || isRateLabel(label))) {
    return rowUnit;
  }

  if (columnUnit) return columnUnit;

  // 행 이름이 비율 이름이면 금액 단위(표 단위)를 붙이지 않음
  if (tableUnit && !(isRateLabel(label) && tableUnit !== "%")) {
    return tableUnit;
  }

  return "";
}
