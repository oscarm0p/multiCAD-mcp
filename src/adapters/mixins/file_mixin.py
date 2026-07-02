"""
File mixin for AutoCAD adapter.

Handles file operations (save, open, close, new, switch, plot/print layouts).
"""

import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List

from core import get_config

logger = logging.getLogger(__name__)

# No plot_config override by default: use whatever plot device is already
# configured in the layout's own page setup. The built-in PDF driver's exact
# name/extension differs across AutoCAD-family applications (e.g. AutoCAD
# ships "DWG To PDF.pc3", ZWCAD ships "DWG to PDF.pc5"), so hardcoding one
# name isn't portable — and most real layouts already have PDF output
# configured (or the caller can pass an explicit plot_config to override it).
DEFAULT_PDF_PLOT_CONFIG = ""


class FileMixin:
    """Mixin for file operations."""

    if TYPE_CHECKING:
        document: Any

        def _get_document(self, operation: str = "operation") -> Any: ...
        def _get_application(self, operation: str = "operation") -> Any: ...
        def _validate_document(self) -> bool: ...
        def resolve_export_path(
            self, filename: str, folder_type: str = "drawings"
        ) -> str: ...

    def save_drawing(
        self, filepath: str = "", filename: str = "", format: str = "dwg"
    ) -> bool:
        """Save drawing to file.

        Args:
            filepath: Full path to save file (e.g., 'C:/drawings/myfile.dwg')
            filename: Just the filename (e.g., 'myfile.dwg'). If provided without
                     filepath, uses configured output directory
            format: File format (dwg, dxf, etc.). Default: dwg

        Returns:
            bool: True if successful, False otherwise

        Note:
            - If both filepath and filename provided, filepath takes precedence
            - If only filename provided, saved to config output directory
            - If neither provided, uses current document name
        """
        try:
            document = self._get_document("save_drawing")
            config = get_config()

            # SECURITY: Resolve output directory first (reference for validation)
            _output_dir = Path(config.output.directory).expanduser().resolve()

            # ========== Determine Filename ==========
            if filepath:
                save_filename = Path(filepath).name
            elif filename:
                save_filename = filename
            else:
                save_filename = None

            # If still no filename, use document name or generate one
            if not save_filename:
                if document.Name:
                    save_filename = document.Name
                else:
                    from datetime import datetime

                    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                    save_filename = f"drawing_{timestamp}.{format}"

            # ========== Ensure Correct File Extension ==========
            # Only add extension if it's not already there
            if not save_filename.lower().endswith(f".{format}"):
                save_filename = f"{save_filename}.{format}"

            # ========== Resolve Final Path using Centralized Utility ==========
            final_path_str = self.resolve_export_path(save_filename, "drawings")
            final_path = Path(final_path_str)

            # Save the drawing
            document.SaveAs(str(final_path))
            logger.info(f"Saved drawing to {final_path}")
            return True
        except Exception as e:
            logger.error(f"Failed to save drawing: {e}")
            return False

    def open_drawing(self, filepath: str) -> bool:
        """Open a drawing file in the CAD application via COM.

        Args:
            filepath: Absolute path to the drawing file to open (e.g. ``C:/drawings/plan.dwg``).

        Returns:
            True if the file was opened successfully, False otherwise.
        """
        try:
            application = self._get_application("open_drawing")
            self.document = application.Documents.Open(filepath)
            logger.info(f"Opened drawing from {filepath}")
            return True
        except Exception as e:
            logger.error(f"Failed to open drawing: {e}")
            return False

    def new_drawing(self) -> bool:
        """Create a new blank drawing document in the CAD application via COM.

        Returns:
            True if the document was created successfully, False otherwise.
        """
        try:
            application = self._get_application("new_drawing")
            self.document = application.Documents.Add()
            self._refresh_document_reference()
            logger.info("Created new blank drawing")
            return True
        except Exception as e:
            logger.error(f"Failed to create new drawing: {e}")
            return False

    def _refresh_document_reference(self, auto_create: bool = True) -> bool:
        """Refresh internal document reference to ActiveDocument.

        This ensures self.document always points to the active document
        in the application. Useful after creating or switching documents.

        Args:
            auto_create: If True and no documents open, create a new one (default: True)

        Returns:
            True if successful, False otherwise
        """
        try:
            application = self._get_application("_refresh_document_reference")

            # Case 1: Documents are open, use the active one
            if application.Documents.Count > 0:
                self.document = application.ActiveDocument
                if self.document is not None:
                    logger.debug(f"Document reference refreshed: {self.document.Name}")
                return True

            # Case 2: No documents open
            if auto_create:
                logger.warning("No documents open. Creating a new blank document...")
                self.document = application.Documents.Add()
                if self.document is not None:
                    logger.info(f"Auto-created new document: {self.document.Name}")
                return True
            else:
                logger.warning("No documents open")
                return False

        except Exception as e:
            logger.error(f"Failed to refresh document reference: {e}")
            return False

    def get_open_drawings(self) -> list:
        """Get list of all open drawing filenames.

        Returns:
            List of drawing names (e.g., ["drawing1.dwg", "drawing2.dwg"])
        """
        try:
            application = self._get_application("get_open_drawings")
            drawings = []

            # Use direct iteration instead of Item indexing
            for doc in application.Documents:
                drawings.append(doc.Name)

            logger.info(f"Found {len(drawings)} open drawings: {drawings}")
            return drawings
        except Exception as e:
            logger.error(f"Failed to get open drawings: {e}")
            return []

    def switch_drawing(self, drawing_name: str) -> bool:
        """Switch to a different open drawing.

        Args:
            drawing_name: Name of the drawing to switch to (e.g., "drawing1.dwg")

        Returns:
            True if successful, False otherwise
        """
        try:
            application = self._get_application("switch_drawing")

            # Use direct iteration instead of Item indexing
            for doc in application.Documents:
                if doc.Name == drawing_name:
                    # Intenta activar a través del documento
                    doc.Activate()
                    # Intenta también forzarlo a nivel de aplicación (ZWCAD/AutoCAD)
                    try:
                        application.ActiveDocument = doc
                    except Exception:
                        pass

                    self.document = doc

                    # Pump Windows messages briefly to let CAD process the GUI switch
                    try:
                        import pythoncom

                        for _ in range(5):
                            pythoncom.PumpWaitingMessages()
                    except ImportError:
                        pass

                    logger.info(f"Switched to drawing: {drawing_name}")
                    return True

            logger.warning(f"Drawing not found: '{drawing_name}'")
            return False

        except Exception as e:
            logger.error(f"Failed to switch drawing: {e}")
            return False

    def close_drawing(self, save_changes: bool = False) -> bool:
        """Close the current drawing.

        Args:
            save_changes: Whether to save changes before closing (default: False)
                         True = save changes
                         False = discard changes without prompting

        Returns:
            True if successful, False otherwise
        """
        try:
            if not self._validate_document() or self.document is None:
                logger.warning("No document to close")
                return False

            document = self.document
            doc_name = document.Name

            # Close document using COM API
            document.Close(save_changes)

            # Try to update connection to remaining open document
            refresh_success = self._refresh_document_reference(auto_create=False)

            if refresh_success and self.document is not None:
                logger.info(
                    f"Closed drawing: {doc_name} (save_changes={save_changes}). "
                    f"Switched to: {self.document.Name}"
                )
            else:
                # No other documents open - attempt to create one to maintain connection
                logger.warning(
                    f"No other documents open after closing {doc_name}. "
                    "Attempting to create a new blank document..."
                )
                try:
                    application = self._get_application("close_drawing_reconnect")
                    self.document = application.Documents.Add()
                    logger.info(
                        f"Closed drawing: {doc_name} (save_changes={save_changes}). "
                        f"Created new document: {self.document.Name}"
                    )
                except Exception as e:
                    self.document = None
                    logger.info(
                        f"Closed drawing: {doc_name} (save_changes={save_changes}). "
                        "Could not create new document."
                    )
                    logger.debug(f"Auto-create error: {e}")

            return True

        except Exception as e:
            logger.error(f"Failed to close drawing: {e}")
            return False

    def list_layouts(self) -> List[str]:
        """List paper space layout (presentation) names in the drawing.

        Excludes "Model" space, which AutoCAD always includes in the
        Layouts collection alongside the actual paper space layouts.

        Returns:
            List of layout names, in their tab order.
        """
        try:
            document = self._get_document("list_layouts")
            layouts = []
            for layout in document.Layouts:
                name = str(layout.Name)
                if name.lower() != "model":
                    layouts.append(name)
            return layouts
        except Exception as e:
            logger.error(f"Failed to list layouts: {e}")
            return []

    def plot_layout(
        self,
        layout_name: str,
        filename: str = "",
        plot_config: str = DEFAULT_PDF_PLOT_CONFIG,
    ) -> Dict[str, Any]:
        """Plot (export) a paper space layout to a PDF file.

        Activates the named layout and plots it via IAcadPlot.PlotToFile.
        By default this uses whatever plot device is already configured in
        the layout's own page setup (paper size, plot area, plot style, and
        printer/plotter — visible in ZWCAD/AutoCAD's Plot dialog for that
        layout). Pass plot_config to override it with a specific PC3/PC5
        driver name instead (e.g. "DWG To PDF.pc3" on AutoCAD, "DWG to
        PDF.pc5" on ZWCAD — the exact name varies by application/install).

        Args:
            layout_name: Name of the paper space layout/tab to plot
            filename: Output PDF filename (default: "{layout_name}.pdf",
                saved to the configured output directory's "sheets" folder)
            plot_config: Optional PC3/PC5 plot configuration name to force.
                Empty (default) uses the layout's already-configured device.

        Returns:
            Dictionary with keys:
            - success (bool)
            - layout (str)
            - path (str, if successful)
            - error (str, if unsuccessful)
        """
        try:
            document = self._get_document("plot_layout")

            target_layout = None
            for layout in document.Layouts:
                if str(layout.Name) == layout_name:
                    target_layout = layout
                    break

            if target_layout is None:
                available = self.list_layouts()
                return {
                    "success": False,
                    "layout": layout_name,
                    "error": (
                        f"Layout '{layout_name}' not found. "
                        f"Available: {', '.join(available)}"
                    ),
                }

            # PlotToFile plots the ACTIVE layout, so it must be activated first
            document.ActiveLayout = target_layout

            save_filename = filename or f"{layout_name}.pdf"
            if not save_filename.lower().endswith(".pdf"):
                save_filename = f"{save_filename}.pdf"
            final_path = self.resolve_export_path(save_filename, "sheets")

            plot = document.Plot
            try:
                plot.QuietErrorMode = True
            except Exception as e:
                logger.debug(f"Could not set QuietErrorMode: {e}")

            if plot_config:
                plot.PlotToFile(final_path, plot_config)
            else:
                plot.PlotToFile(final_path)

            logger.info(f"Plotted layout '{layout_name}' to {final_path}")
            return {"success": True, "layout": layout_name, "path": final_path}

        except Exception as e:
            logger.error(f"Failed to plot layout '{layout_name}': {e}")
            return {"success": False, "layout": layout_name, "error": str(e)}
