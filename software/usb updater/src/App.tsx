import { useEffect, useMemo, useState } from 'react'

interface LogEntry extends UpdateLog { id: number }

const initialProgress: UpdateProgress = {
  stage: 'idle',
  percent: 0,
  message: 'select a T1OS update and an existing T1OS USB.',
}

export default function App() {
  const bridge = window.t1osUpdater
  const [logo, setLogo] = useState('')
  const [update, setUpdate] = useState<UpdateInfo | null>(null)
  const [targets, setTargets] = useState<UpdateTarget[]>([])
  const [selectedDisk, setSelectedDisk] = useState('')
  const [acknowledged, setAcknowledged] = useState(false)
  const [loadingTargets, setLoadingTargets] = useState(true)
  const [running, setRunning] = useState(false)
  const [progress, setProgress] = useState(initialProgress)
  const [error, setError] = useState('')
  const [logs, setLogs] = useState<LogEntry[]>([])
  const [detailsOpen, setDetailsOpen] = useState(false)

  const selectedTarget = useMemo(
    () => targets.find((target) => String(target.diskNumber) === selectedDisk) ?? null,
    [selectedDisk, targets],
  )
  const compatible = Boolean(update && selectedTarget && selectedTarget.version === update.fromVersion)

  const refreshTargets = async () => {
    setLoadingTargets(true)
    setError('')
    try {
      const nextTargets = await bridge.listTargets()
      setTargets(nextTargets)
      setSelectedDisk((current) => nextTargets.some((item) => String(item.diskNumber) === current) ? current : '')
    } catch (loadError) {
      setTargets([])
      setSelectedDisk('')
      setError(loadError instanceof Error ? loadError.message : String(loadError))
    } finally {
      setLoadingTargets(false)
    }
  }

  useEffect(() => {
    const removeProgress = bridge.onProgress((next) => {
      setProgress(next)
      if (next.stage === 'error') setDetailsOpen(true)
    })
    const removeState = bridge.onState((next) => {
      setRunning(next.running)
      if (!next.running && next.succeeded) setAcknowledged(false)
    })
    let nextId = 1
    const removeLog = bridge.onLog((entry) => {
      setLogs((current) => [...current.slice(-99), { ...entry, id: nextId++ }])
    })
    void bridge.getLogo().then(setLogo).catch((reason: Error) => setError(reason.message))
    void bridge.detectUpdate().then((detected) => { if (detected) setUpdate(detected) })
      .catch((reason: Error) => setError(reason.message))
    void refreshTargets()
    return () => { removeProgress(); removeState(); removeLog() }
  }, [])

  const chooseUpdate = async () => {
    setError('')
    try {
      const chosen = await bridge.chooseUpdate()
      if (chosen) {
        setUpdate(chosen)
        setAcknowledged(false)
        setProgress(initialProgress)
        setLogs([])
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason))
    }
  }

  const beginUpdate = async () => {
    if (!update || !selectedTarget || !compatible || !acknowledged || running) return
    setError('')
    setLogs([])
    setDetailsOpen(false)
    try {
      const result = await bridge.startUpdate({
        bundlePath: update.path,
        diskNumber: selectedTarget.diskNumber,
        serialNumber: selectedTarget.serialNumber,
      })
      if (!result.accepted) setError(result.message ?? 'the update could not be started.')
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason))
    }
  }

  const ready = Boolean(update && selectedTarget && compatible && acknowledged && !running)
  const statusClass = progress.stage === 'complete'
    ? 'status status--complete'
    : progress.stage === 'error' || error ? 'status status--error' : 'status'

  return (
    <main className="app-shell">
      <header className="brand">
        {logo && <img src={logo} alt="The One OS logo" />}
        <div><p>USB updater</p><h1>The One OS</h1></div>
      </header>

      <section className="selection" aria-label="update settings">
        <div className="field">
          <div className="field-heading">
            <label>The One OS update</label>
            <button className="quiet-button" disabled={running} onClick={() => void chooseUpdate()} type="button">browse</button>
          </div>
          {update ? (
            <div className="selected-item">
              <div className="selected-copy">
                <strong>{update.name}</strong>
                <span>{update.fromVersion} → {update.toVersion} · {update.sizeMiB} MiB · kernel {update.kernelRelease}</span>
              </div>
              <div className="badges"><span>{update.changedFiles} files</span><span>data kept</span></div>
            </div>
          ) : (
            <button className="empty-selection" disabled={running} onClick={() => void chooseUpdate()} type="button">choose an update .t1os file</button>
          )}
        </div>

        <div className="field">
          <div className="field-heading">
            <label htmlFor="usb-target">existing T1OS USB</label>
            <button className="quiet-button" disabled={running || loadingTargets} onClick={() => void refreshTargets()} type="button">
              {loadingTargets ? 'checking…' : 'refresh'}
            </button>
          </div>
          <select
            id="usb-target"
            disabled={running || loadingTargets || targets.length === 0}
            onChange={(event) => { setSelectedDisk(event.target.value); setAcknowledged(false) }}
            value={selectedDisk}
          >
            <option value="">{targets.length ? 'select a T1OS USB' : 'no eligible T1OS USB drives found'}</option>
            {targets.map((target) => (
              <option key={`${target.diskNumber}-${target.serialNumber}`} value={target.diskNumber}>
                disk {target.diskNumber} · {target.model} · T1OS {target.version} · {target.sizeGiB} GiB
              </option>
            ))}
          </select>
          {selectedTarget && (
            <p className={compatible ? 'target-detail target-detail--compatible' : 'target-detail target-detail--incompatible'}>
              {selectedTarget.hasUser ? 'user account present' : 'no user account yet'} · {compatible ? `ready for ${update?.toVersion}` : `requires T1OS ${update?.fromVersion}`}
            </p>
          )}
        </div>

        <label className={`update-warning${compatible ? ' update-warning--active' : ''}`}>
          <input
            checked={acknowledged}
            disabled={!compatible || running}
            onChange={(event) => setAcknowledged(event.target.checked)}
            type="checkbox"
          />
          <span>I understand listed system files will be updated. My account, expanse, logs, and other personal files will be preserved.</span>
        </label>
      </section>

      <section className="update-area" aria-live="polite">
        <div className="progress-track" aria-label="update progress" aria-valuemax={100} aria-valuemin={0} aria-valuenow={progress.percent} role="progressbar">
          <span style={{ width: `${Math.max(0, Math.min(100, progress.percent))}%` }} />
        </div>
        <p className={statusClass}>{error || progress.message}</p>
        <button className="update-button" disabled={!ready} onClick={() => void beginUpdate()} type="button">
          {running ? 'updating…' : `update${update ? ` to ${update.toVersion}` : ' The One OS'}`}
        </button>
      </section>

      {logs.length > 0 && (
        <details className="details" onToggle={(event) => setDetailsOpen(event.currentTarget.open)} open={detailsOpen}>
          <summary>details</summary>
          <div className="log" role="log">
            {logs.map((entry) => <p className={entry.error ? 'log-error' : undefined} key={entry.id}>{entry.line}</p>)}
          </div>
        </details>
      )}

      <footer>Windows · administrator access required</footer>
    </main>
  )
}
