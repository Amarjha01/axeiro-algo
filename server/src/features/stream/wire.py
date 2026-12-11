"""Public wire fields from https://assets.upstox.com/feed/market-data-feed/v3/MarketDataFeed.proto."""
from google.protobuf import descriptor_pb2 as pb, descriptor_pool, message_factory

PACKAGE = 'com.upstox.marketdatafeederv3udapi.rpc.proto'
file = pb.FileDescriptorProto(name='axeiro_upstox_v3.proto', package=PACKAGE, syntax='proto3')
F = pb.FieldDescriptorProto


def add_enum(name, values):
    enum = file.enum_type.add(name=name)
    for i, value in enumerate(values):
        enum.value.add(name=value, number=i)


add_enum('Type', ('initial_feed', 'live_feed', 'market_info'))
add_enum('MarketStatus', ('PRE_OPEN_START', 'PRE_OPEN_END', 'NORMAL_OPEN', 'NORMAL_CLOSE', 'CLOSING_START', 'CLOSING_END'))


def message(name, fields):
    msg = file.message_type.add(name=name)
    for name_, number, type_, *extra in fields:
        field = msg.field.add(name=name_, number=number, type=type_, label=extra[1] if len(extra) > 1 else F.LABEL_OPTIONAL)
        if extra:
            field.type_name = f'.{PACKAGE}.{extra[0]}'
    return msg


def add_map(msg, field_name, field_num, value_type, value_name):
    entry = msg.nested_type.add(name=field_name[:1].upper() + field_name[1:] + 'Entry')
    entry.options.map_entry = True
    entry.field.add(name='key', number=1, type=F.TYPE_STRING, label=F.LABEL_OPTIONAL)
    entry.field.add(name='value', number=2, type=value_type, label=F.LABEL_OPTIONAL, type_name=f'.{PACKAGE}.{value_name}')
    msg.field.add(name=field_name, number=field_num, type=F.TYPE_MESSAGE, label=F.LABEL_REPEATED,
                  type_name=f'.{PACKAGE}.{msg.name}.{entry.name}')


message('LTPC', [('ltp', 1, F.TYPE_DOUBLE), ('ltt', 2, F.TYPE_INT64), ('ltq', 3, F.TYPE_INT64)])
message('Quote', [('bidQ', 1, F.TYPE_INT64), ('bidP', 2, F.TYPE_DOUBLE), ('askQ', 3, F.TYPE_INT64), ('askP', 4, F.TYPE_DOUBLE)])
message('MarketLevel', [('bidAskQuote', 1, F.TYPE_MESSAGE, 'Quote', F.LABEL_REPEATED)])
message('MarketFullFeed', [('ltpc', 1, F.TYPE_MESSAGE, 'LTPC'), ('marketLevel', 2, F.TYPE_MESSAGE, 'MarketLevel'), ('vtt', 6, F.TYPE_INT64)])
message('IndexFullFeed', [('ltpc', 1, F.TYPE_MESSAGE, 'LTPC')])
message('FullFeed', [('marketFF', 1, F.TYPE_MESSAGE, 'MarketFullFeed'), ('indexFF', 2, F.TYPE_MESSAGE, 'IndexFullFeed')])
message('FirstLevelWithGreeks', [('ltpc', 1, F.TYPE_MESSAGE, 'LTPC'), ('firstDepth', 2, F.TYPE_MESSAGE, 'Quote'), ('vtt', 4, F.TYPE_INT64)])
message('Feed', [('ltpc', 1, F.TYPE_MESSAGE, 'LTPC'), ('fullFeed', 2, F.TYPE_MESSAGE, 'FullFeed'), ('firstLevelWithGreeks', 3, F.TYPE_MESSAGE, 'FirstLevelWithGreeks')])
message('StatusInfo', [('status', 1, F.TYPE_STRING), ('updatedTime', 2, F.TYPE_INT64)])
info = message('MarketInfo', [])
add_map(info, 'segmentStatus', 1, F.TYPE_ENUM, 'MarketStatus')
add_map(info, 'preOpenSessionStatus', 3, F.TYPE_MESSAGE, 'StatusInfo')
response = message('FeedResponse', [('type', 1, F.TYPE_ENUM, 'Type'), ('currentTs', 3, F.TYPE_INT64), ('marketInfo', 4, F.TYPE_MESSAGE, 'MarketInfo')])
add_map(response, 'feeds', 2, F.TYPE_MESSAGE, 'Feed')
pool = descriptor_pool.DescriptorPool()
pool.Add(file)
FeedResponse = message_factory.GetMessageClass(pool.FindMessageTypeByName(f'{PACKAGE}.FeedResponse'))
