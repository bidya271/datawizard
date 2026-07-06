export default function AppDialog({
  open,
  title,
  message = '',
  showInput = false,
  inputLabel = 'Name',
  inputValue = '',
  onInputChange = () => {},
  placeholder = '',
  onCancel = () => {},
  onConfirm = () => {},
  confirmText = 'Save',
  confirmDisabled = false,
  danger = false,
}) {
  if (!open) return null
  return (
    <div className="dashboard-modal-overlay" onClick={onCancel}>
      <div className="dashboard-modal kb-dialog" onClick={e => e.stopPropagation()}>
        <h3>{title}</h3>
        {message ? <p className="muted kb-dialog-msg">{message}</p> : null}
        {showInput && (
          <label>
            <span>{inputLabel}</span>
            <input
              type="text"
              value={inputValue}
              onChange={e => onInputChange(e.target.value)}
              placeholder={placeholder}
              autoFocus
            />
          </label>
        )}
        <div className="form-actions">
          <button type="button" className="btn-secondary" onClick={onCancel}>Cancel</button>
          <button
            type="button"
            className={`btn-primary-sm ${danger ? 'danger' : ''}`}
            onClick={onConfirm}
            disabled={confirmDisabled}
          >
            {confirmText}
          </button>
        </div>
      </div>
    </div>
  )
}
