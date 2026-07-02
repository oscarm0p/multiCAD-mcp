"""
Block mixin for AutoCAD adapter.

Handles block creation and management operations.
"""

import logging
import math
from typing import List, Any, Dict, TYPE_CHECKING

from core import CADInterface, CADOperationError, InvalidParameterError, Coordinate

if TYPE_CHECKING:
    from core import Point

logger = logging.getLogger(__name__)


# AutoCAD internal Field syntax templates.
# {obj_id} is substituted with the numeric ObjectID of the source entity
# (obtained via IAcadEntity.ObjectID), as required by the \_ObjId Field code.
# Field types that reference a source object (area, perimeter, length) require
# a source_handle; date and filename are drawing/system-level fields and do not.
#
# NOTE: AcObjProp has no "Perimeter" property (confirmed live: it evaluates to
# "####", AutoCAD's marker for an invalid field property). For closed shapes
# (polylines, etc.) the "Length" property already returns the total/closed
# length, i.e. the perimeter, so "perimeter" reuses the same property as
# "length" and only exists as a more intuitive alias for callers.
FIELD_TEMPLATES: Dict[str, str] = {
    "area": '%<\\AcObjProp Object(%<\\_ObjId {obj_id}>%).Area \\f "%lu2%pr2%ct8[m²]">%',
    "perimeter": (
        '%<\\AcObjProp Object(%<\\_ObjId {obj_id}>%).Length \\f "%lu2%pr2">%'
    ),
    "length": '%<\\AcObjProp Object(%<\\_ObjId {obj_id}>%).Length \\f "%lu2%pr2">%',
    "date": '%<\\AcVar Date \\f "M/d/yyyy">%',
    "filename": '%<\\AcVar Dwgname \\f "%s2">%',
}

# Field types whose template requires a source entity's ObjectID
FIELD_TYPES_REQUIRING_SOURCE = {"area", "perimeter", "length"}


class BlockMixin:
    """Mixin for block operations."""

    if TYPE_CHECKING:

        def _validate_connection(self) -> None: ...

        def _get_application(self, operation: str = "operation") -> Any: ...

        def _get_document(self, operation: str = "operation") -> Any: ...

        def _to_variant_array(self, point: Point) -> Any: ...

        def _objects_to_variant_array(self, objects: List[Any]) -> Any: ...

        def _to_radians(self, degrees: float) -> float: ...

        def _track_entity(self, entity: Any, entity_type: str) -> None: ...

        def _safe_get_property(
            self, obj: Any, property_name: str, default: Any = None
        ) -> Any: ...

        def refresh_view(self) -> bool: ...
        def _apply_properties(
            self,
            entity: Any,
            layer: str,
            color: str | int,
            lineweight: int = 0,
        ) -> None: ...

    def create_block_from_entities(
        self,
        block_name: str,
        entity_handles: List[str],
        insertion_point: Coordinate = (0.0, 0.0, 0.0),
        description: str = "",
    ) -> Dict[str, Any]:
        """Create a block from specified entities.

        Args:
            block_name: Name for the new block
            entity_handles: List of entity handles to include in block
            insertion_point: Base point for block definition (default: 0,0,0)
            description: Optional block description

        Returns:
            Dictionary with operation status and details

        Raises:
            CADOperationError: If block creation fails
            InvalidParameterError: If parameters are invalid
        """
        try:
            self._validate_connection()
            app = self._get_application("create_block_from_entities")
            document = app.ActiveDocument

            # Validate block name
            if not block_name or not isinstance(block_name, str):
                raise InvalidParameterError(
                    "block_name", block_name, "Block name must be a non-empty string"
                )

            # Check if block already exists
            try:
                _ = document.Blocks.Item(block_name)
                # If we get here, block exists
                raise CADOperationError(
                    "create_block",
                    f"Block '{block_name}' already exists. Choose a different name.",
                )
            except CADOperationError:
                # Re-raise our error
                raise
            except Exception:
                # Block doesn't exist (Item() raised exception), continue
                pass

            # Convert insertion point
            insert_pt = CADInterface.normalize_coordinate(insertion_point)
            insert_pt_variant = self._to_variant_array(insert_pt)

            # Create block definition
            block_def = document.Blocks.Add(insert_pt_variant, block_name)

            # Set description if provided
            if description:
                try:
                    block_def.Comments = description
                except Exception as e:
                    logger.warning(f"Could not set block description: {e}")

            # Get entities from handles
            entities = []
            failed_handles = []
            for handle in entity_handles:
                try:
                    entity = document.HandleToObject(handle)
                    entities.append(entity)
                except Exception as e:
                    logger.warning(f"Could not get entity with handle {handle}: {e}")
                    failed_handles.append(handle)

            if not entities:
                raise CADOperationError(
                    "create_block",
                    f"No valid entities found from {len(entity_handles)} handles provided",
                )

            # Convert entities to variant array
            entities_variant = self._objects_to_variant_array(entities)

            # Copy entities to block definition
            try:
                document.CopyObjects(entities_variant, block_def)
            except Exception as e:
                raise CADOperationError(
                    "create_block",
                    f"Failed to copy entities to block: {str(e)}",
                )

            logger.info(
                f"Created block '{block_name}' with {len(entities)} entities "
                f"at insertion point {insert_pt}"
            )

            return {
                "success": True,
                "block_name": block_name,
                "total_handles": len(entity_handles),
                "entities_added": len(entities),
                "failed_handles": failed_handles,
                "insertion_point": insert_pt,
            }

        except (CADOperationError, InvalidParameterError):
            raise
        except Exception as e:
            logger.error(f"Failed to create block from entities: {e}")
            raise CADOperationError("create_block", str(e))

    def create_block_from_selection(
        self,
        block_name: str,
        insertion_point: Coordinate = (0.0, 0.0, 0.0),
        description: str = "",
    ) -> Dict[str, Any]:
        """Create a block from currently selected entities.

        Args:
            block_name: Name for the new block
            insertion_point: Base point for block definition (default: 0,0,0)
            description: Optional block description

        Returns:
            Dictionary with operation status and details

        Raises:
            CADOperationError: If block creation fails or no entities selected
            InvalidParameterError: If parameters are invalid
        """
        try:
            self._validate_connection()
            app = self._get_application("create_block_from_selection")
            document = app.ActiveDocument

            # Validate block name
            if not block_name or not isinstance(block_name, str):
                raise InvalidParameterError(
                    "block_name", block_name, "Block name must be a non-empty string"
                )

            # Check if block already exists
            try:
                _ = document.Blocks.Item(block_name)
                # If we get here, block exists
                raise CADOperationError(
                    "create_block",
                    f"Block '{block_name}' already exists. Choose a different name.",
                )
            except CADOperationError:
                # Re-raise our error
                raise
            except Exception:
                # Block doesn't exist (Item() raised exception), continue
                pass

            # Get currently selected entities
            try:
                selection_set = document.PickfirstSelectionSet
                entity_count = selection_set.Count

                if entity_count == 0:
                    raise CADOperationError(
                        "create_block",
                        "No entities selected. Please select entities in the drawing first.",
                    )

                # Convert selection to list of entities
                entities = []
                for i in range(entity_count):
                    entities.append(selection_set.Item(i))

                logger.debug(f"Retrieved {len(entities)} entities from selection")

            except Exception as e:
                raise CADOperationError(
                    "create_block",
                    f"Failed to get selected entities: {str(e)}",
                )

            # Convert insertion point
            insert_pt = CADInterface.normalize_coordinate(insertion_point)
            insert_pt_variant = self._to_variant_array(insert_pt)

            # Create block definition
            block_def = document.Blocks.Add(insert_pt_variant, block_name)

            # Set description if provided
            if description:
                try:
                    block_def.Comments = description
                except Exception as e:
                    logger.warning(f"Could not set block description: {e}")

            # Convert entities to variant array
            entities_variant = self._objects_to_variant_array(entities)

            # Copy entities to block definition
            try:
                document.CopyObjects(entities_variant, block_def)
            except Exception as e:
                raise CADOperationError(
                    "create_block",
                    f"Failed to copy entities to block: {str(e)}",
                )

            logger.info(
                f"Created block '{block_name}' from {len(entities)} selected entities "
                f"at insertion point {insert_pt}"
            )

            return {
                "success": True,
                "block_name": block_name,
                "entities_added": len(entities),
                "insertion_point": insert_pt,
            }

        except (CADOperationError, InvalidParameterError):
            raise
        except Exception as e:
            logger.error(f"Failed to create block from selection: {e}")
            raise CADOperationError("create_block", str(e))

    def insert_block(
        self,
        block_name: str,
        insertion_point: Coordinate,
        scale_x: float = 1.0,
        scale_y: float = 1.0,
        scale_z: float = 1.0,
        rotation: float = 0.0,
        layer: str = "0",
        color: str = "white",
        attributes: Dict[str, str] | None = None,
        _skip_refresh: bool = False,
    ) -> str:
        """Insert a block reference in the drawing.

        Args:
            block_name: Name of the block to insert
            insertion_point: Point where to insert the block (x,y) or (x,y,z)
            scale_x: X scale factor (default: 1.0)
            scale_y: Y scale factor (default: 1.0)
            scale_z: Z scale factor (default: 1.0)
            rotation: Rotation angle in degrees (default: 0.0)
            layer: Layer to place the block on (default: "0")
            color: Color for the block reference (default: "white")
            attributes: Dictionary of attribute tag -> value pairs to set (optional)
            _skip_refresh: Internal flag to skip view refresh (used for batch operations)

        Returns:
            Handle of the inserted block reference

        Raises:
            CADOperationError: If block doesn't exist or insertion fails
        """
        try:
            document = self._get_document("insert_block")

            # Normalize insertion point to 3D
            point = CADInterface.normalize_coordinate(insertion_point)
            point_array = self._to_variant_array(point)

            # Convert rotation to radians
            rotation_rad = self._to_radians(rotation)

            # Check if block exists
            block_exists = False
            try:
                for block in document.Blocks:
                    if block.Name == block_name:
                        block_exists = True
                        break
            except Exception as e:
                logger.warning(f"Failed to verify block existence: {e}")

            if not block_exists:
                available_blocks = self.list_blocks()
                raise CADOperationError(
                    "insert_block",
                    f"Block '{block_name}' not found. Available blocks: {', '.join(available_blocks)}",
                )

            # Insert the block
            block_ref = document.ModelSpace.InsertBlock(
                point_array,
                block_name,
                scale_x,
                scale_y,
                scale_z,
                rotation_rad,
            )

            # Apply layer and color properties
            self._apply_properties(block_ref, layer, color)

            # Set attributes if provided
            if (
                attributes
                and hasattr(block_ref, "HasAttributes")
                and block_ref.HasAttributes
            ):
                try:
                    attr_lookup = {k.upper(): v for k, v in attributes.items()}
                    for attr in block_ref.GetAttributes():
                        tag_upper = str(attr.TagString).upper()
                        if tag_upper in attr_lookup:
                            attr.TextString = str(attr_lookup[tag_upper])
                            logger.debug(
                                f"Set attribute {attr.TagString} = {attr_lookup[tag_upper]}"
                            )
                except Exception as e:
                    logger.warning(f"Failed to set some attributes: {e}")

            self._track_entity(block_ref, "block")

            if not _skip_refresh:
                self.refresh_view()

            logger.info(
                f"Inserted block '{block_name}' at {insertion_point} "
                f"(scale: {scale_x},{scale_y},{scale_z}, rotation: {rotation}°)"
            )
            return str(block_ref.Handle)

        except CADOperationError:
            raise
        except Exception as e:
            logger.error(f"Failed to insert block '{block_name}': {e}")
            raise CADOperationError("insert_block", str(e))

    def list_blocks(self) -> List[str]:
        """Get list of all block definitions in the drawing.

        Returns:
            List of block names (excludes system blocks that start with *)

        Note:
            System blocks (like *Model_Space, *Paper_Space) are filtered out
        """
        try:
            document = self._get_document("list_blocks")
            blocks: List[str] = []

            for block in document.Blocks:
                try:
                    block_name = str(block.Name)
                    # Filter out system blocks (start with *)
                    if not block_name.startswith("*"):
                        blocks.append(block_name)
                except Exception as e:
                    logger.debug(f"Failed to get block name: {e}")
                    continue

            logger.info(f"Found {len(blocks)} blocks in drawing")
            return blocks

        except Exception as e:
            logger.error(f"Failed to list blocks: {e}")
            return []

    def get_block_counts(self, block_names: List[str] | None = None) -> Dict[str, int]:
        """Get instant counts of block insertions using SelectionSets.

        Args:
            block_names: Optional list of specific blocks to count. If None, counts all blocks.

        Returns:
            Dictionary mapping block names to insertion counts
        """
        import time
        import pythoncom
        import win32com.client
        from contextlib import contextmanager

        try:
            self._validate_connection()
            document = self._get_document("get_block_counts")

            if block_names is None:
                block_names = self.list_blocks()

            block_counts = {}
            perf_start = time.perf_counter()

            @contextmanager
            def _temp_ss(doc, name):
                try:
                    doc.SelectionSets.Item(name).Delete()
                except Exception:
                    pass
                ss = doc.SelectionSets.Add(name)
                try:
                    yield ss
                finally:
                    try:
                        ss.Delete()
                    except Exception:
                        pass

            def to_variant_array(types, values):
                return win32com.client.VARIANT(types, values)

            # Filter by 0="INSERT" and 2="BlockName"
            ft = to_variant_array(pythoncom.VT_ARRAY | pythoncom.VT_I2, [0, 2])

            with _temp_ss(document, "MCP_BLOCK_COUNTS") as ss:
                for bname in block_names:
                    fd = to_variant_array(
                        pythoncom.VT_ARRAY | pythoncom.VT_VARIANT, ["INSERT", bname]
                    )
                    try:
                        ss.Clear()
                        ss.Select(5, None, None, ft, fd)  # 5 = acSelectionSetAll
                        count = ss.Count
                        if count > 0:
                            block_counts[bname] = count
                    except Exception as e:
                        logger.debug(f"Failed to count block {bname}: {e}")

            elapsed = time.perf_counter() - perf_start
            logger.info(f"[PERF] Block counting via SelectionSets took {elapsed:.3f}s")

            return block_counts

        except Exception as e:
            logger.error(f"Failed to get block counts: {e}")
            return {}

    def get_block_info(self, block_name: str) -> Dict[str, Any]:
        """Get detailed information about a block definition.

        Args:
            block_name: Name of the block

        Returns:
            Dictionary with block information:
            - Name: Block name
            - Origin: Block insertion base point (x, y, z)
            - ObjectCount: Number of entities in the block
            - IsXRef: Whether the block is an external reference
            - Comments: Block comments/description
        """
        try:
            document = self._get_document("get_block_info")

            # Find the block
            block_obj = None
            for block in document.Blocks:
                if block.Name == block_name:
                    block_obj = block
                    break

            if block_obj is None:
                logger.warning(f"Block '{block_name}' not found")
                return {}

            # Get block origin
            try:
                origin = block_obj.Origin
                origin_coords = (
                    (origin[0], origin[1], origin[2]) if origin else (0, 0, 0)
                )
            except Exception:
                origin_coords = (0, 0, 0)

            # Get block properties
            block_info = {
                "Name": str(block_obj.Name),
                "Origin": origin_coords,
                "ObjectCount": self._safe_get_property(block_obj, "Count", 0),
                "IsXRef": self._safe_get_property(block_obj, "IsXRef", False),
                "Comments": self._safe_get_property(block_obj, "Comments", ""),
            }

            return block_info

        except Exception as e:
            logger.error(f"Failed to get block info for '{block_name}': {e}")
            return {}

    def get_block_references(self, block_name: str) -> List[Dict[str, Any]]:
        """Get all references (instances) of a specific block in the drawing.

        Args:
            block_name: Name of the block to find references for

        Returns:
            List of dictionaries with reference information:
            - Handle: Block reference handle
            - InsertionPoint: Insertion point (x, y, z)
            - ScaleFactors: Scale factors (x, y, z)
            - Rotation: Rotation angle in degrees
            - Layer: Layer name
        """
        try:
            document = self._get_document("get_block_references")
            references: List[Dict[str, Any]] = []

            # Iterate through all entities in ModelSpace
            for entity in document.ModelSpace:
                try:
                    # Check if entity is a block reference
                    if entity.ObjectName == "AcDbBlockReference":
                        # Check if it's the block we're looking for
                        if entity.Name == block_name:
                            # Get insertion point
                            try:
                                ins_point = entity.InsertionPoint
                                insertion_point = (
                                    ins_point[0],
                                    ins_point[1],
                                    ins_point[2],
                                )
                            except Exception:
                                insertion_point = (0, 0, 0)

                            # Get scale factors
                            scale_x = self._safe_get_property(
                                entity, "XScaleFactor", 1.0
                            )
                            scale_y = self._safe_get_property(
                                entity, "YScaleFactor", 1.0
                            )
                            scale_z = self._safe_get_property(
                                entity, "ZScaleFactor", 1.0
                            )

                            # Get rotation (convert from radians to degrees)
                            rotation_rad = self._safe_get_property(
                                entity, "Rotation", 0.0
                            )
                            rotation_deg = rotation_rad * 180.0 / math.pi

                            ref_info = {
                                "Handle": str(entity.Handle),
                                "InsertionPoint": insertion_point,
                                "ScaleFactors": (scale_x, scale_y, scale_z),
                                "Rotation": round(rotation_deg, 2),
                                "Layer": str(
                                    self._safe_get_property(entity, "Layer", "0")
                                ),
                            }
                            references.append(ref_info)

                except Exception as e:
                    logger.debug(f"Error processing entity: {e}")
                    continue

            logger.info(f"Found {len(references)} references of block '{block_name}'")
            return references

        except Exception as e:
            logger.error(f"Failed to get block references for '{block_name}': {e}")
            return []

    def get_block_attributes(self, handle: str) -> Dict[str, str]:
        """Get all attributes from a block reference.

        Args:
            handle: Handle of the block reference entity

        Returns:
            Dictionary of attribute tag -> value pairs
        """
        try:
            document = self._get_document("get_block_attributes")
            entity = document.HandleToObject(handle)

            if not hasattr(entity, "HasAttributes") or not entity.HasAttributes:
                logger.debug(f"Entity {handle} has no attributes")
                return {}

            attributes: Dict[str, str] = {}
            for attr in entity.GetAttributes():
                tag = str(attr.TagString)
                value = str(attr.TextString)
                attributes[tag] = value

            logger.debug(f"Retrieved {len(attributes)} attributes from block {handle}")
            return attributes

        except Exception as e:
            logger.error(f"Failed to get block attributes: {e}")
            return {}

    def set_block_attributes(self, handle: str, attributes: Dict[str, str]) -> bool:
        """Set attributes on a block reference.

        Args:
            handle: Handle of the block reference entity
            attributes: Dictionary of attribute tag -> value pairs to set

        Returns:
            True if at least one attribute was set, False otherwise
        """
        try:
            document = self._get_document("set_block_attributes")
            entity = document.HandleToObject(handle)

            if not hasattr(entity, "HasAttributes") or not entity.HasAttributes:
                logger.warning(f"Entity {handle} has no attributes")
                return False

            attr_lookup = {k.upper(): v for k, v in attributes.items()}
            set_count = 0

            for attr in entity.GetAttributes():
                tag_upper = str(attr.TagString).upper()
                if tag_upper in attr_lookup:
                    attr.TextString = str(attr_lookup[tag_upper])
                    set_count += 1
                    logger.debug(
                        f"Set attribute {attr.TagString} = {attr_lookup[tag_upper]}"
                    )

            self.refresh_view()
            logger.info(f"Set {set_count} attributes on block {handle}")
            return set_count > 0

        except Exception as e:
            logger.error(f"Failed to set block attributes: {e}")
            return False

    def set_field_attr(
        self,
        handle: str,
        tag: str,
        field_type: str,
        source_handle: str | None = None,
    ) -> Dict[str, Any]:
        """Set a dynamic AutoCAD Field on a block attribute.

        Fields are special strings that AutoCAD evaluates and keeps updated
        automatically, e.g. linking an attribute's value to the area of a
        polyline. This locates the block reference by handle, finds the
        attribute by TAG, writes the internal Field syntax via
        SetTextString, and forces an update (UPDATEFIELD + Regen) so the
        value is evaluated immediately.

        Args:
            handle: Handle of the block reference containing the attribute
            tag: Attribute TAG to set the field on (case-insensitive)
            field_type: One of "area", "perimeter", "length", "date", "filename"
            source_handle: Handle of the entity the field reads from. Required
                for "area", "perimeter", and "length"; ignored for "date" and
                "filename"

        Returns:
            Dictionary with operation status and details:
            - success (bool)
            - handle, tag, field_type, source_handle
            - field_string: the raw Field syntax written to the attribute

        Raises:
            InvalidParameterError: If field_type is unsupported or source_handle
                is missing when required
            CADOperationError: If the block, attribute, or source entity cannot
                be found, or the field could not be applied
        """
        try:
            self._validate_connection()
            document = self._get_document("set_field_attr")

            field_type_lower = (field_type or "").lower()
            if field_type_lower not in FIELD_TEMPLATES:
                raise InvalidParameterError(
                    "field_type",
                    field_type,
                    f"Unsupported field_type. Supported: "
                    f"{', '.join(FIELD_TEMPLATES.keys())}",
                )

            needs_source = field_type_lower in FIELD_TYPES_REQUIRING_SOURCE
            if needs_source and not source_handle:
                raise InvalidParameterError(
                    "source_handle",
                    source_handle,
                    f"field_type '{field_type_lower}' requires a source_handle",
                )

            # Locate the block reference by handle
            try:
                block_ref = document.HandleToObject(handle)
            except Exception as e:
                raise CADOperationError(
                    "set_field_attr",
                    f"Block reference with handle '{handle}' not found: {e}",
                )

            if not hasattr(block_ref, "HasAttributes") or not block_ref.HasAttributes:
                raise CADOperationError(
                    "set_field_attr",
                    f"Block reference '{handle}' has no attributes",
                )

            # Find the attribute by TAG (case-insensitive)
            tag_upper = str(tag).upper()
            target_attr = None
            for attr in block_ref.GetAttributes():
                if str(attr.TagString).upper() == tag_upper:
                    target_attr = attr
                    break

            if target_attr is None:
                raise CADOperationError(
                    "set_field_attr",
                    f"Attribute tag '{tag}' not found on block reference '{handle}'",
                )

            # Build the Field string
            if needs_source:
                try:
                    source_obj = document.HandleToObject(source_handle)
                    obj_id = source_obj.ObjectID
                except Exception as e:
                    raise CADOperationError(
                        "set_field_attr",
                        f"Source entity with handle '{source_handle}' not found: {e}",
                    )
                field_string = FIELD_TEMPLATES[field_type_lower].format(obj_id=obj_id)
            else:
                field_string = FIELD_TEMPLATES[field_type_lower]

            # Apply the field to the attribute
            try:
                target_attr.SetTextString(field_string)
            except AttributeError:
                # Some CAD variants may not expose SetTextString on attributes
                target_attr.TextString = field_string
            except Exception as e:
                raise CADOperationError(
                    "set_field_attr",
                    f"Failed to set field on attribute '{tag}': {e}",
                )

            # Force field evaluation so the value shows immediately.
            #
            # Regen() is a synchronous COM call and reliably re-evaluates fields
            # when FIELDEVAL includes the "on regen" bit (16), which is part of
            # the default FIELDEVAL=31. It must run BEFORE the SendCommand below:
            # SendCommand only queues keystrokes into the command line for later
            # processing, so calling a synchronous COM method right after it can
            # interrupt/clear the pending command before it executes, leaving
            # "_-UPDATEFIELD" un-run. Doing Regen first sidesteps that race and
            # covers the default configuration on its own.
            try:
                document.Regen(1)  # acAllViewports
            except Exception as e:
                logger.debug(f"Regen failed: {e}")

            # Best-effort fallback for drawings where FIELDEVAL doesn't include
            # the regen bit: explicitly force-update all fields. "_ALL" (not
            # "ALL") is required for locale independence: selection keywords,
            # like command names, need the underscore prefix or they silently
            # fail to match on non-English CAD locales.
            try:
                document.SendCommand("_-UPDATEFIELD\n_ALL\n\n")
            except Exception as e:
                logger.debug(f"UPDATEFIELD command failed: {e}")

            logger.info(
                f"Set field '{field_type_lower}' on attribute '{tag}' of block "
                f"{handle}"
                + (f" (source: {source_handle})" if needs_source else "")
            )

            return {
                "success": True,
                "handle": handle,
                "tag": tag,
                "field_type": field_type_lower,
                "source_handle": source_handle,
                "field_string": field_string,
            }

        except (CADOperationError, InvalidParameterError):
            raise
        except Exception as e:
            logger.error(f"Failed to set field attribute: {e}")
            raise CADOperationError("set_field_attr", str(e))
