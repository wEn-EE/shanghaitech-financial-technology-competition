"""Read a new Protobuf message with both generations of the binary contract."""
from google.protobuf import descriptor_pb2 as desc, descriptor_pool, message_factory


def report_type(extra):
    file = desc.FileDescriptorProto(name="report.proto", package="lab", syntax="proto3")
    msg = file.message_type.add(name="Report")
    msg.field.add(name="pos", number=1, type=desc.FieldDescriptorProto.TYPE_INT64)
    msg.oneof_decl.add(name="evidence")
    msg.field.add(name="cov_bp2", number=2, type=desc.FieldDescriptorProto.TYPE_STRING,
                  oneof_index=0)
    if extra:
        msg.field.add(name="quality", number=3, type=desc.FieldDescriptorProto.TYPE_STRING)
    pool = descriptor_pool.DescriptorPool()
    pool.Add(file)
    return message_factory.GetMessageClass(pool.FindMessageTypeByName("lab.Report"))


if __name__ == "__main__":
    old, new = report_type(False), report_type(True)
    for value in (None, "0", "-11/3"):
        produced = new(pos=2, quality="checked")
        if value is not None:
            produced.cov_bp2 = value
        read = old.FromString(produced.SerializeToString())
        actual = read.cov_bp2 if read.HasField("cov_bp2") else None
        relayed = new.FromString(read.SerializeToString())
        assert (read.pos, actual, relayed.quality) == (2, value, "checked")
        print(repr(actual), relayed.quality)
