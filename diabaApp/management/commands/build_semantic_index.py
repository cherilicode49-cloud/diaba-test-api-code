from django.core.management.base import BaseCommand, CommandError

from diabaApp.services.semantic_search_service import build_semantic_index


class Command(BaseCommand):
    help = "Build or refresh the AI semantic FAISS index for active products."

    def add_arguments(self, parser):
        parser.add_argument(
            "--batch-size",
            type=int,
            default=50,
            help="Number of products to embed per API batch (default: 50).",
        )

    def handle(self, *args, **options):
        batch_size = max(1, options["batch_size"])

        def _on_progress(done, total):
            self.stdout.write(f"Indexed {done}/{total} products...")

        try:
            count, provider, model = build_semantic_index(
                batch_size=batch_size,
                progress_callback=_on_progress,
            )
        except Exception as exc:
            raise CommandError(str(exc)) from exc

        self.stdout.write(
            self.style.SUCCESS(
                f"Semantic FAISS index built successfully: {count} products using {provider} ({model})."
            )
        )
