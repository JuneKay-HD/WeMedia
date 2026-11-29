export function taskWarning(task) {
  if (task?.status !== 'FAILED') return '';
  const latest = task.errors?.at(-1);
  return typeof latest?.message === 'string' && latest.message.trim()
    ? latest.message
    : '任务执行失败，请查看后端日志。';
}
