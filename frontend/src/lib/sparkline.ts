/** Missing values split the path; no zero-fill or interpolation across gaps. */
export function buildSparklinePaths(data: number[]) {
  const finite = data.filter(Number.isFinite);
  if (finite.length < 2) return [];
  const min = Math.min(...finite),
    max = Math.max(...finite),
    range = max - min || 1;
  const paths: string[] = [];
  let segment = '';
  data.forEach((value, index) => {
    if (!Number.isFinite(value)) {
      if (segment) paths.push(segment);
      segment = '';
      return;
    }
    const x = (index / Math.max(1, data.length - 1)) * 100;
    const y = max === min ? 25 : 46 - ((value - min) / range) * 40;
    segment += `${segment ? ' L' : 'M'}${x.toFixed(2)},${y.toFixed(2)}`;
  });
  if (segment) paths.push(segment);
  return paths;
}
