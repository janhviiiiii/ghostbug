import { Ghost } from "../components/Ghost.jsx";
import { Link } from "../router.jsx";

export default function NotFound() {
  return (
    <main className="hero wrap empty">
      <div className="hero-text">
        <div className="eyebrow eyebrow-bad">(404) · page not found</div>
        <h1 className="display hero-title">This page is a <span className="accent-word">ghost.</span></h1>
        <p className="lead">There is nothing at <code>{location.pathname}</code>.</p>
        <Link className="btn btn-primary" to="/">← Home</Link>
      </div>
      <div className="hero-art" aria-hidden="true"><Ghost size={200} className="float" watch /></div>
    </main>
  );
}
