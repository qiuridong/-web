/** UI-only typography normalization. Stored, copied and exported source stays unchanged. */
export function displayText(value: string): string {
  return value
    .replace(/\u2705/gu, '[成功]')
    .replace(/\u274c/gu, '[失败]')
    .replace(/\u26a0\ufe0f?/gu, '[注意]')
    .replace(
      /[\p{Extended_Pictographic}\p{Regional_Indicator}\p{Emoji_Modifier}]/gu,
      '',
    )
    .replace(/\uFE0F|\u200D|\u20E3/gu, '');
}
