// A profile picture where a companion's colours stand, at their size: your
// companion in the ring of the table on the Collection's stage, or a
// companion still to come. It chooses nothing, so it takes no tap. With no
// `look` (a table that comes with no ring) the row is kept with nothing in it.
import { SeatPortrait } from "../boards/SeatPortrait";

export const ProfileCircle = ({ look, ring }: { look: string | null; ring?: string | undefined }) => (
  <div className="coll-swatches char-swatches coll-profile">
    {look === null ? null : <SeatPortrait key={ring ?? ""} className="coll-profile-picture" look={look} ring={ring} size={56} />}
  </div>
);
