import { Link } from 'react-router-dom';

interface NotFoundProps {
  title?: string;
  message?: React.ReactNode;
  backTo?: string;
  backLabel?: string;
}

export function NotFound({
  title = 'Page not found',
  message = "The page you're looking for doesn't exist.",
  backTo = '/',
  backLabel = '← Go home',
}: NotFoundProps) {
  return (
    <div className="ld">
      <Link to={backTo} className="ld-back">
        {backLabel}
      </Link>
      <div className="ld-notfound">
        <h1 className="page-title">{title}</h1>
        <p className="page-desc">{message}</p>
      </div>
    </div>
  );
}
