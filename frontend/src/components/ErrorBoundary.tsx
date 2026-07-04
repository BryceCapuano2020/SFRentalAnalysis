import { Component, type ErrorInfo, type ReactNode } from 'react';
import { Link } from 'react-router-dom';

interface ErrorBoundaryProps {
  children: ReactNode;
  fallback?: ReactNode;
  /** Changing this (e.g. route pathname) clears a caught error. */
  resetKey?: unknown;
}

interface ErrorBoundaryState {
  error: Error | null;
}

// Class component required: React error boundaries have no hook equivalent.
export class ErrorBoundary extends Component<ErrorBoundaryProps, ErrorBoundaryState> {
  state: ErrorBoundaryState = { error: null };

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error('ErrorBoundary caught:', error, info.componentStack);
  }

  componentDidUpdate(prevProps: ErrorBoundaryProps) {
    if (this.state.error && prevProps.resetKey !== this.props.resetKey) {
      this.setState({ error: null });
    }
  }

  render() {
    if (!this.state.error) return this.props.children;
    if (this.props.fallback) return this.props.fallback;

    return (
      <div className="ld">
        <div className="ld-notfound">
          <h1 className="page-title">Something went wrong</h1>
          <p className="page-desc">
            This page hit an unexpected error. Reloading usually fixes it.
          </p>
          <div style={{ display: 'flex', gap: 12, alignItems: 'center' }}>
            <button
              onClick={() => window.location.reload()}
              style={{
                background: 'transparent',
                color: 'var(--ink)',
                border: '1px solid var(--border-strong)',
                borderRadius: 'var(--radius)',
                padding: '5px 12px',
                cursor: 'pointer',
                fontSize: 13,
                fontFamily: 'var(--font-sans)',
              }}
            >
              Reload
            </button>
            <Link to="/" className="ld-back">
              ← Go to Dashboard
            </Link>
          </div>
        </div>
      </div>
    );
  }
}
