// Timer events use epoch milliseconds; persisted snapshots use epoch seconds.
export function timerSeconds(timer, now=Date.now()) {
  const end=Number(timer.ends_at??timer.ends);
  if(Number.isFinite(end)&&end>0)return Math.max(0,(end>100_000_000_000?end/1000:end)-now/1000);
  return Math.max(0,Number(timer.seconds)||0);
}
